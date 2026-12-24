"""Identify SID register writes, distinguishing initial and runtime lanes."""

from pycparser import c_ast as c

from .c import query as q
from .cursors import _constant, source_text

_BASE = 0xD400
_STRIDE = 7
_VOICES = 3
_WRITABLE = 25
_LANES = sum(1 << (i * _STRIDE) for i in range(_VOICES))
_REGISTERS = ("frequency", "frequency", "pwm", "pwm")


def _bytes(unit, decl):
    name = unit.sema[decl].type.canon.split("[")[0].removeprefix("const ")
    return name in ("uint8_t", "unsigned char") or any(
        isinstance(t, c.Typedef) and t.name == name and unit.sema[t].type.canon == "unsigned char"
        for t in unit.ast.ext
    )


def _initializer(unit, table):
    """Find a byte table in a static initializer, possibly behind a slice macro."""
    base, displacement = table.name, 0
    if isinstance(base, c.Cast):
        base = base.expr
    if isinstance(base, c.BinaryOp) and base.op == "+":
        displacement = _constant(base.right)
        base = base.left
    if not isinstance(base, c.ID) or displacement is None or displacement < 0:
        return {}
    for decl in unit.ast.ext:
        if not (
            isinstance(decl, c.Decl)
            and isinstance(decl.init, c.InitList)
            and unit.sema[decl].ref == unit.sema[base].ref
        ):
            continue
        if not _bytes(unit, decl):
            return {}
        entries = decl.init.exprs[displacement : displacement + _VOICES]
        offsets = [_constant(x) for x in entries]
        if set(offsets) == set(range(0, _VOICES * _STRIDE, _STRIDE)):
            result = {
                "storage": base.name,
                "displacement": displacement,
                "offsets": offsets,
                "evidence": "initializer",
                "voices": [x // _STRIDE for x in offsets],
            }
            lane = _constant(table.subscript)
            if (
                lane is not None
                and 0 <= lane < _VOICES
                and unit.sema[decl].type.canon.startswith("const ")
            ):
                result["fixed"] = offsets[lane]
            return result
    return {}


def _dynamic(index, vertex, term):
    unit = index.unit
    _, offset = index.source(vertex, term)
    result = {
        "offset": source_text(unit, offset),
        "voices": [],
        "evidence": "unresolved",
        "lane": "",
    }
    if (
        isinstance(offset, c.ArrayRef)
        and unit.sema[offset].type.canon.removeprefix("const ") == "unsigned char"
    ):
        result["lane"] = source_text(unit, offset.subscript)
        result.update(_initializer(unit, offset))
    elif isinstance(offset, c.BinaryOp) and offset.op == "*":
        for stride, lane in ((offset.left, offset.right), (offset.right, offset.left)):
            if _constant(stride) == _STRIDE:
                result["evidence"] = "stride"
                result["lane"] = lane.name if isinstance(lane, c.ID) else unit.source(lane) or ""
                break
    return result


def _target(index, vertex, call):
    if (
        not isinstance(call, c.FuncCall)
        or q.callee(call) != "io_write"
        or len(q.arguments(call)) != 2
    ):
        return None
    vertex, address = index.source(vertex, q.arguments(call)[0])
    literal = _constant(address)
    if literal is not None:
        return (literal - _BASE, None) if _BASE <= literal < _BASE + _WRITABLE else None
    if isinstance(address, c.BinaryOp) and address.op == "+":
        for base, offset in ((address.left, address.right), (address.right, address.left)):
            reg = _constant(base)
            if reg is not None and _BASE <= reg < _BASE + _STRIDE:
                return reg - _BASE, _dynamic(index, vertex, offset)
    return None


def register_mask(index, vertex, call):
    """Candidate SID registers as bits 0..24, with address evidence.

    A dynamic offset tags all three matching voice registers unless a
    constant subscript selects one in an immutable offset table.
    """
    target = _target(index, vertex, call)
    if target is None:
        return 0, "unrecognized"
    register, dynamic = target
    if dynamic is None:
        return 1 << register, "constant"
    lanes = 1 << dynamic["fixed"] if "fixed" in dynamic else _LANES
    return lanes << register, dynamic["evidence"]


def resolve(index, vertex, call):
    """Describe a direct io_write. Dynamic bases only identify candidate registers."""
    target = _target(index, vertex, call)
    if target is None:
        return None
    offset, result = target
    voice, register = divmod(offset, _STRIDE)
    if voice >= _VOICES or register >= len(_REGISTERS):
        return None
    if result is None:
        result = {"lane": str(voice), "voices": [voice], "evidence": "constant"}
    else:
        result.pop("fixed", None)
        if result["evidence"] == "stride":
            result["evidence"] = "unresolved"
    return {"output": _REGISTERS[register], "byte": "hi" if register % 2 else "lo", **result}
