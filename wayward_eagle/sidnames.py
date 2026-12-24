"""SID display names from register consumers across play calls."""

from collections import defaultdict
import re
from pycparser import c_ast as c

from . import legible, sidtaint
from .c import query as q
from .c.flow import parameters

_FIELDS = (
    "frequency",
    "frequency",
    "pulse",
    "pulse",
    "wave_control",
    "attack_decay",
    "sustain_release",
) * 3 + ("cutoff", "cutoff", "resonance_routing", "mode_volume")
_SUFFIX = {"value": "input", "guard": "condition", "address": "address", "control": "control"}
_ORDER = ("value", "guard", "address", "control")


def _label(mask):
    fields = {field for i, field in enumerate(_FIELDS) if mask & (1 << i)}
    if len(fields) == 1:
        name = fields.pop()
        if name in ("frequency", "pulse", "cutoff"):
            part = {i % 7 % 2 for i in range(25) if mask & (1 << i)}
            if len(part) == 1:
                return name + ("_high" if part.pop() else "_low")
        return name
    if fields and fields <= {"attack_decay", "sustain_release"}:
        return "envelope"
    return None


def _identity(unit, ref, params):
    if isinstance(ref, tuple):
        return "view", ref[1]
    sym = unit.c.symbols.get(ref)
    if not sym or sym.kind not in {"VarDecl", "ParmVarDecl"} or not sym.name:
        return None
    if sym.kind == "ParmVarDecl" and sym.node not in params:
        return None
    if sym.function is None and sym.kind == "VarDecl":
        return "global", sym.name
    if legible.opaque([sym.name]):
        return "local", sym.name
    return None


def _suggestions(unit, spans, evidence_pair=None):
    """Report unresolved dynamic addresses separately from resolved consumers."""
    trusted, masks = evidence_pair or sidtaint.symbol_masks(unit)
    params = {p for f in unit.functions for p in parameters(f)}
    for ref, positions in spans.items():
        scope, name = _identity(unit, ref, params) or (None, None)
        if not scope:
            continue
        evidence = masks.get(ref, {})
        role = next((k for k in _ORDER if evidence.get(k)), None)
        field = _label(evidence[role]) if role else None
        tentative = bool(role and trusted.get(ref, {}).get(role) != evidence[role])
        prefix = "possible_" if tentative else ""
        yield ref, {
            "scope": scope,
            "line": unit.c.text.count(b"\n", 0, min(positions)[0]) + 1,
            "original": name,
            "role": role,
            "field": field,
            "tentative": tentative,
            "registers": sidtaint.describe(evidence[role]) if role else "",
            "suggested": f"{prefix}{field}_{_SUFFIX[role]}_{name}" if field else None,
        }


def _locations(unit):
    spans = defaultdict(set)
    for node in q.walk(unit.c.ast):
        if not isinstance(node, (c.Decl, c.ID)):
            continue
        info = unit.c.sema.get(node)
        if not info:
            continue
        loc = info.loc if isinstance(node, c.Decl) else info.begin
        if loc and loc.file == unit.c.path and (not loc.macro or loc.arg):
            spans[info.ref].add((loc.offset, loc.offset + loc.toklen))
    for node, name in unit.c.macros.items():
        if isinstance(node, (c.Cast, c.ID, c.BinaryOp)) and name:
            loc = unit.c.sema[node].begin
            if (
                loc.file == unit.c.path
                and isinstance(node, c.Cast)
                and isinstance(node.to_type.type, c.PtrDecl)
            ):
                spans["view", name].add((loc.offset, loc.offset + loc.toklen))
    return spans


def preview(unit):
    """Return display-only C bytes and a per-declaration evidence ledger."""
    spans = _locations(unit)
    return render(unit, spans, _suggestions(unit, spans))


def render(unit, spans, suggestions):
    """Substitute only whole identifiers with a consistent spelling."""
    taken = set(re.findall(rb"\b\w+\b", unit.c.text))
    edits = {}
    rows = []
    for ref, row in suggestions:
        rows.append(row)
        if not row["suggested"]:
            continue
        name = row["suggested"].encode()
        if (
            name in taken
            or not spans[ref]
            or any(unit.c.text[a:b] != row["original"].encode() for a, b in spans[ref])
        ):
            row["suggested"] = None
            continue
        for span in spans[ref]:
            edits[span] = name
    out = bytearray()
    pos = 0
    for (a, b), value in sorted(edits.items()):
        out.extend(unit.c.text[pos:a])
        out.extend(value)
        pos = b
    return bytes(out + unit.c.text[pos:]), rows
