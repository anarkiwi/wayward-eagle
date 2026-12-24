"""Share generated runtime guards on GCC and clang with the parsed header configuration."""

from collections import defaultdict
import re
from typing import NamedTuple

from pycparser import c_ast as c

from . import fixedguard, query as q
from .front import Opaque
from .model import INTEGERS
from .stmt import fresh


class Site(NamedTuple):
    """One complete guarded call, preserving the parenthesized controlling expression."""

    fd: c.FuncDef
    start: int
    stop: int
    condition: str
    reason: str


def eligible(unit, fd):
    """A standalone function definition that can have helpers inserted before it."""
    source = unit.source(fd)
    return bool(source) and not any(
        token in source for token in ("#", "\\", "__func__", "__FUNCTION__", "%:")
    )


def _signatures(unit):
    """Externally linked non-returning void prototypes with exactly one integer argument."""
    for decl in unit.ast.ext:
        if not isinstance(decl, c.Decl) or not isinstance(decl.type, c.FuncDecl):
            continue
        sym = unit.symbol(decl)
        params = decl.type.args
        if (
            not sym
            or not sym.noreturn
            or sym.storage == "static"
            or not params
            or len(params.params) != 1
        ):
            continue
        info = unit.info(params.params[0])
        if info and info.type and info.type.canon in INTEGERS:
            yield sym.id, (unit.range(decl)[0].offset, sym.name, info.type.qual)


def _call(unit, guard):
    """A direct single call with a literal argument in a braced then arm."""
    arm = guard.iftrue
    if guard.iffalse or not isinstance(arm, c.Compound) or len(arm.block_items or ()) != 1:
        return None
    call = arm.block_items[0]
    if (
        not isinstance(call, c.FuncCall)
        or not q.callee(call)
        or unit.info(call).type.canon != "void"
    ):
        return None
    args = q.arguments(call)
    if len(args) != 1 or not isinstance(args[0], c.Constant) or args[0].type != "int":
        return None
    reason = unit.source(args[0])
    if not reason or not re.fullmatch(
        r"\{\s*" + re.escape(q.callee(call)) + r"\s*\(\s*" + re.escape(reason) + r"\s*\)\s*;\s*\}",
        unit.source(arm) or "",
    ):
        return None
    return unit.info(call).ref, reason


def _sites(unit, fd, signatures):
    """Unmodified runtime guards with neither nonlocal control nor discarded source."""
    guards = list(fixedguard.edits(unit, fd))
    for node in q.walk(fd.body):
        if not isinstance(node, c.If):
            continue
        call = _call(unit, node)
        if not call or call[0] not in signatures or not unit.source(node):
            continue
        if signatures[call[0]][0] >= unit.range(fd)[0].offset:
            continue
        first, last = unit.range(node)
        a, b = first.offset, last.offset + last.toklen
        if any(a < end and start < b for start, end, _ in guards):
            continue
        head = unit.text[a : unit.range(node.iftrue)[0].offset].decode()
        match = re.fullmatch(r"if\s*(\(.*\))\s*", head, re.S)
        if not match or "/*" in head or "//" in head:
            continue
        if any(isinstance(n, (Opaque, c.Goto, c.Label)) for n in q.walk(node.cond)):
            continue
        yield call[0], Site(fd, a, b, match[1], call[1])


def _helper(name, callee, typ, taken):
    """Pass the condition exactly once, with the same scalar truth conversion as if."""
    failed = fresh("failed", taken)
    reason = fresh("reason", taken)
    return (
        "static inline __attribute__((always_inline)) "
        f"void {name}(_Bool {failed}, {typ} {reason}) {{\n"
        f"  if ({failed})\n    {callee}({reason});\n"
        "}\n"
    ).encode()


def edits(unit, taken):
    """Map each affected definition to byte edits, introducing the helper at first use."""
    signatures = dict(_signatures(unit))
    if not signatures or any(t in unit.text for t in (b"__LINE__", b"__COUNTER__")):
        return {}
    groups = defaultdict(list)
    for fd in unit.functions:
        if eligible(unit, fd):
            for key, site in _sites(unit, fd, signatures):
                groups[key].append(site)
    result = defaultdict(list)
    for key, sites in groups.items():
        if len(sites) < 2:
            continue
        _, callee, typ = signatures[key]
        name = fresh(callee + "_if", taken)
        taken.add(name)
        fd = sites[0].fd
        pos = unit.range(fd)[0].offset
        result[fd].append((pos, pos, _helper(name, callee, typ, taken)))
        for site in sites:
            invocation = f"{name}({site.condition}, {site.reason});"
            result[site.fd].append((site.start, site.stop, invocation.encode()))
    return dict(result)
