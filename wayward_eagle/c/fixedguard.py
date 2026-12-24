"""Source edits for generated guards whose conditions are fixed by the parsed header."""

from pycparser import c_ast as c

from . import consts, query as q
from .front import Opaque


def _literal(unit, node):
    """Only integer literals and operators, including object-like numeric macros."""
    if isinstance(node, (c.BinaryOp, c.UnaryOp)):
        return True
    if not isinstance(node, c.Constant) or node.type != "int":
        return False
    info = unit.info(node)
    return not info.begin.macro or (node in unit.macros and not info.spelling.file.startswith("<"))


def _arm(unit, guard):
    """The replacement bytes including the taken arm's braces, or None if unsafe."""
    if not all(_literal(unit, n) for n in q.walk(guard.cond)):
        return None
    taken = consts.constant_truth(guard.cond)
    dead = guard.iffalse if taken else guard.iftrue
    if taken is None or (dead and _uses_private(unit, dead)):
        return None
    for arm in (guard.iftrue, guard.iffalse):
        if arm is not None and (not isinstance(arm, c.Compound) or unit.source(arm) is None):
            return None
    source = unit.source(guard)
    if not source or any(t in source for t in ("/*", "//", "#", "\\", "%:")):
        return None
    if any(isinstance(n, (c.Label, c.Goto, c.Case, c.Default, Opaque)) for n in q.walk(guard)):
        return None
    arm = guard.iftrue if taken else guard.iffalse
    return unit.source(arm).encode() if arm else b""


def _uses_private(unit, arm):
    """Discarding this arm could strand a parameter, local or internal definition."""
    for node in q.walk(arm):
        if isinstance(node, c.ID):
            sym = unit.symbol(node)
            if not sym or sym.function is not None or sym.storage == "static":
                return True
    return False


def _edit(unit, node, replacement):
    first, last = unit.range(node)
    a, b = first.offset, last.offset + last.toklen
    if not replacement:
        text = unit.text
        left = text.rfind(b"\n", 0, a) + 1
        right = text.find(b"\n", b)
        if right >= 0 and not text[left:a].strip() and not text[b:right].strip():
            return left, right + 1, b""
    return a, b, replacement


def edits(unit, fd):
    """Yield disjoint byte edits of complete block statements for this macro configuration."""
    if b"__LINE__" in unit.text or b"__COUNTER__" in unit.text:
        return
    pending = [(fd.body, None)]
    while pending:
        node, parent = pending.pop()
        if isinstance(node, c.If) and isinstance(parent, c.Compound):
            replacement = _arm(unit, node)
            if replacement is not None:
                yield _edit(unit, node, replacement)
                continue
        pending.extend((kid, node) for kid in reversed(q.kids(node)))
