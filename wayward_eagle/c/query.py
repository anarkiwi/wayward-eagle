"""Queries over ``c_ast`` nodes: children, walks, structural equality, what a node reads,
writes, jumps to and calls. Each works on bare ``c_ast``; given a :class:`Unit`, equality
and the variable queries use clang's declarations and types instead of names."""

from __future__ import annotations

import copy
import weakref
from typing import NamedTuple

from pycparser import c_ast

#: Unary operators that store to their operand.
INC_DEC = frozenset(("++", "--", "p++", "p--"))
LOOPS = (c_ast.While, c_ast.DoWhile, c_ast.For)
JUMPS = (c_ast.Goto, c_ast.Break, c_ast.Continue, c_ast.Return)
#: ``c_ast`` nodes that spell a type rather than compute a value.
TYPES = (
    c_ast.TypeDecl,
    c_ast.PtrDecl,
    c_ast.ArrayDecl,
    c_ast.FuncDecl,
    c_ast.IdentifierType,
    c_ast.Typename,
    c_ast.Struct,
    c_ast.Union,
    c_ast.Enum,
)


def kids(n):
    """The child nodes of ``n``, in order (a computed ``goto``'s expression included)."""
    if isinstance(n, c_ast.Goto):
        return [n.name] if isinstance(n.name, c_ast.Node) else []
    return [c for _, c in n.children()]


def walk(n, stop=()):
    """``n`` and every node under it in preorder, not entering children of a type in
    ``stop``."""
    todo = [n]
    while todo:
        c = todo.pop()
        yield c
        got = kids(c) if isinstance(c, c_ast.Goto) else [k for _, k in c.children()]
        if stop:
            got = [k for k in got if not isinstance(k, stop)]
        got.reverse()
        todo += got


def statements(n):
    """The statements of a compound statement, or ``[n]`` for any other statement."""
    if isinstance(n, c_ast.Compound):
        return list(n.block_items or ())
    return [] if n is None else [n]


def commas(n):
    """Every comma expression in ``n``: an ``ExprList`` that is no call's arguments."""
    args = {id(c.args) for c in walk(n) if isinstance(c, c_ast.FuncCall)}
    return [c for c in walk(n) if isinstance(c, c_ast.ExprList) and id(c) not in args]


def _attrs(n):
    """``n``'s attributes but its child nodes."""
    out = []
    for a in n.attr_names:
        v = getattr(n, a)
        if not isinstance(v, c_ast.Node):
            out.append(tuple(v) if isinstance(v, list) else v)
    return tuple(out)


class Shape:  # pylint: disable=too-few-public-methods
    """The structure of a tree, one object for equal trees while any holds it: ``of`` its
    root's type, its attributes and its children's shapes."""

    __slots__ = ("of", "__weakref__")

    def __init__(self, of):
        self.of = of


_SHAPES = weakref.WeakKeyDictionary()
_SHARED = weakref.WeakValueDictionary()


def _shape(n):
    """The :class:`Shape` of ``n``, memoized: nodes are never changed once built."""
    got = _SHAPES.get(n)
    if got is None:
        of = (type(n).__name__, _attrs(n), tuple(map(key, kids(n))))
        got = _SHARED.get(of)
        if got is None:
            got = _SHARED[of] = Shape(of)
        _SHAPES[n] = got
    return got


def key(n, unit=None, by_name=False, converted=True):
    """``n``'s structure, equal exactly when the trees are. Given ``unit``: a name by the
    identity of its declaration (``by_name``: by its name and whether it is at file scope), a
    declaration by its name and canonical type, an expression by its canonical type and
    implicit casts too (``converted`` False: not those its context applies to ``n`` itself)."""
    if n is None:
        return None
    if unit is None:
        return _shape(n)
    info = unit.sema.get(n)
    extra = _attrs(n)
    if isinstance(n, c_ast.ID) and info is not None and info.ref is not None:
        sym = unit.symbols.get(info.ref)
        extra = (n.name, sym.function is None if by_name else info.ref)
    if info is not None and info.type is not None:
        extra += (info.type.canon,)
        extra += (tuple((c.kind, c.type.canon) for c in info.casts),) if converted else ()
    sub = tuple(key(c, unit, by_name) for c in kids(n) if not isinstance(c, TYPES))
    if isinstance(n, (c_ast.Cast, c_ast.Typename)) or (
        isinstance(n, c_ast.UnaryOp) and isinstance(n.expr, c_ast.Typename)
    ):
        sub += tuple(key(c) for c in kids(n) if isinstance(c, TYPES))
    return (type(n).__name__, extra, sub)


def clone(n):
    """A copy of ``n`` sharing no node or list with it, each ``coord`` shared."""
    out = object.__new__(type(n))
    for slot in n.__slots__:
        if slot != "__weakref__":
            v = getattr(n, slot)
            if isinstance(v, c_ast.Node):
                v = clone(v)
            elif isinstance(v, list):
                v = [clone(x) if isinstance(x, c_ast.Node) else x for x in v]
            setattr(out, slot, v)
    return out


def replaced(n, f):
    """``n`` with each node for which ``f`` gives a node replaced by it, outermost first; the
    unchanged subtrees shared, nothing changed in place."""
    got = f(n)
    if got is not None:
        return got
    out = None
    for name, child in n.children():
        new = replaced(child, f)
        if new is not child:
            out = out or copy.copy(n)
            attr, _, index = name.partition("[")
            if index:
                items = list(getattr(out, attr))
                items[int(index[:-1])] = new
                setattr(out, attr, items)
            else:
                setattr(out, attr, new)
    return out or n


def renamed(e, mapping):
    """Expression ``e`` reading ``mapping[v]`` (a variable's name or an expression) wherever
    it reads variable ``v``."""
    skip = {
        id(x.lvalue if isinstance(x, c_ast.Assignment) else x.name)
        for x in walk(e)
        if (isinstance(x, c_ast.Assignment) and x.op == "=") or isinstance(x, c_ast.FuncCall)
    } | {id(x.field) for x in walk(e) if isinstance(x, c_ast.StructRef)}

    def f(x):
        if isinstance(x, c_ast.ID) and id(x) not in skip and x.name in mapping:
            got = mapping[x.name]
            return c_ast.ID(got, x.coord) if isinstance(got, str) else got
        return None

    return replaced(e, f)


def equal(a, b, unit=None):
    """Whether ``a`` and ``b`` are equal trees (:func:`key`)."""
    return key(a, unit) == key(b, unit)


def spelled(tree, name):
    """Whether type tree ``tree`` is spelled as the one type name ``name``."""
    return isinstance(tree, c_ast.TypeDecl) and getattr(tree.type, "names", None) == [name]


def is_void(tree):
    """Whether type tree ``tree`` is plain ``void``."""
    return spelled(tree, "void")


def stored(n):
    """The operand ``n`` stores to when it is an assignment, increment or decrement."""
    if isinstance(n, c_ast.Assignment):
        return n.lvalue
    if isinstance(n, c_ast.UnaryOp) and n.op in INC_DEC:
        return n.expr
    return None


def variable(e):
    """The name an lvalue is, when it is a plain variable (``c_ast.ID``)."""
    return e if isinstance(e, c_ast.ID) else None


def calls(n):
    """Every call in ``n``."""
    return [c for c in walk(n) if isinstance(c, c_ast.FuncCall)]


def callee(call):
    """The name a call calls, None for a call through an expression."""
    return call.name.name if isinstance(call.name, c_ast.ID) else None


def arguments(call):
    """The argument expressions of a call."""
    return list(call.args.exprs) if call.args is not None else []


def subscripts(n):
    """``(node, base, index)`` of every array subscript in ``n``."""
    return [(c, c.name, c.subscript) for c in walk(n) if isinstance(c, c_ast.ArrayRef)]


def jumps(n):
    """Every ``goto``, ``break``, ``continue`` and ``return`` in ``n``."""
    return [c for c in walk(n) if isinstance(c, JUMPS)]


def labels(n):
    """The names of the labels in ``n``."""
    return {c.name for c in walk(n) if isinstance(c, c_ast.Label)}


def targets(n):
    """The labels the ``goto`` statements in ``n`` name."""
    return {c.name for c in walk(n) if isinstance(c, c_ast.Goto) and isinstance(c.name, str)}


def addressed(n):
    """The names whose address ``n`` takes."""
    return {
        c.expr.name
        for c in walk(n)
        if isinstance(c, c_ast.UnaryOp) and c.op == "&" and isinstance(c.expr, c_ast.ID)
    }


def writes(n):
    """The variables ``n`` stores to: assigned, incremented or decremented, at any depth."""
    out = set()
    for c in walk(n):
        if isinstance(c, c_ast.Decl) and c.name and c.init is not None:
            out.add(c.name)
        var = variable(stored(c))
        if var is not None:
            out.add(var.name)
    return out


def reads(n):
    """The variables ``n`` reads: every name it mentions but a called function's and an
    assignment's target (a compound assignment's target is read)."""
    skips = {
        id(c.lvalue)
        for c in walk(n)
        if isinstance(c, c_ast.Assignment) and c.op == "=" and variable(c.lvalue) is not None
    }
    out, todo = set(), [n]
    while todo:
        c = todo.pop()
        if c is None or id(c) in skips or isinstance(c, TYPES):
            continue
        if isinstance(c, c_ast.ID):
            out.add(c.name)
        elif isinstance(c, c_ast.StructRef):
            todo.append(c.name)
        elif isinstance(c, c_ast.FuncCall) and isinstance(c.name, c_ast.ID):
            todo.append(c.args)
        else:
            todo += kids(c)
    return out


def names(n):
    """The variables ``n`` reads or writes."""
    return reads(n) | writes(n)


def casts(n, unit, implicit=False):
    """``(node, kind, from, to)`` of each cast in ``n``, clang's cast kind and the
    :class:`~wayward_eagle.c.Type` converted from and to: its explicit casts, or with
    ``implicit`` the conversions clang applies to each node's value too."""
    out = []
    for c in walk(n):
        info = unit.sema.get(c)
        if info is None:
            continue
        if info.cast is not None and c.expr in unit.sema:
            out.append((c, info.cast, unit.sema[c.expr].converted, info.type))
        if implicit:
            frm = info.type
            for x in info.casts:
                out.append((c, x.kind, frm, x.type))
                frm = x.type
    return out


LOGICAL = ("&&", "||")
#: Expressions a sequence of logical operators continues through, as clang-tidy counts it.
THROUGH = (
    c_ast.BinaryOp,
    c_ast.UnaryOp,
    c_ast.Cast,
    c_ast.TernaryOp,
    c_ast.ArrayRef,
    c_ast.StructRef,
    c_ast.Assignment,
    c_ast.ExprList,
)


def cognitive(n, nest=0, logic=None):
    """SonarSource's cognitive complexity of ``n`` at nesting ``nest``, as clang-tidy's
    ``readability-function-cognitive-complexity`` counts it: ``if``, ``?:``, ``switch`` and
    loops one plus their nesting, ``else if``, ``else``, ``goto`` and each sequence of like
    logical operators (``logic`` the one ``n`` is in) one; bodies one level deeper."""
    return sum(part.cost for part in cognitive_parts(n, nest, logic))


class CognitivePart(NamedTuple):
    """A contribution to cognitive complexity and the controls enclosing its evaluation."""

    node: c_ast.Node
    kind: str
    cost: int
    ancestors: tuple[c_ast.Node, ...]


def cognitive_parts(n, nest=0, logic=None):
    """Yield the contributions to :func:`cognitive` in preorder. Ancestors are the
    controls whose bodies contain the contribution, outermost first. An else belongs to
    the false arm, and each else-if starts at the depth of the first if."""
    yield from _parts(n, nest, logic, ())


def _parts(n, nest, logic, ancestors):
    if n is None:
        return
    if isinstance(n, c_ast.If):
        yield from _branches(n, nest, ancestors)
        return
    if isinstance(n, (*LOOPS, c_ast.Switch)):
        kind = "do-while" if isinstance(n, c_ast.DoWhile) else type(n).__name__.lower()
        yield CognitivePart(n, kind, 1 + nest, ancestors)
        heads = (n.init, n.cond, n.next) if isinstance(n, c_ast.For) else (n.cond,)
        for head in heads:
            yield from _parts(head, nest, None, ancestors)
        yield from _parts(n.stmt, nest + 1, None, ancestors + (n,))
        return
    if isinstance(n, c_ast.TernaryOp):
        yield CognitivePart(n, "ternary", 1 + nest, ancestors)
        yield from _parts(n.cond, nest, logic, ancestors)
        for arm in (n.iftrue, n.iffalse):
            yield from _parts(arm, nest + 1, logic, ancestors + (n,))
        return
    if isinstance(n, c_ast.BinaryOp) and n.op in LOGICAL:
        if n.op != logic:
            yield CognitivePart(n, n.op, 1, ancestors)
        logic = n.op
    elif not isinstance(n, THROUGH):
        if isinstance(n, c_ast.Goto):
            yield CognitivePart(n, "goto", 1, ancestors)
        logic = None
    for child in kids(n):
        if not isinstance(child, TYPES):
            yield from _parts(child, nest, logic, ancestors)


def _branches(n, nest, ancestors):
    """A bare goto arm contributes no jump cost."""
    kind, cost = "if", 1 + nest
    while True:
        yield CognitivePart(n, kind, cost, ancestors)
        yield from _parts(n.cond, nest, None, ancestors)
        nested = ancestors + (n,)
        if not isinstance(n.iftrue, c_ast.Goto):
            yield from _parts(n.iftrue, nest + 1, None, nested)
        if not isinstance(n.iffalse, c_ast.If):
            break
        n, kind, cost = n.iffalse, "else-if", 1
    if n.iffalse is not None:
        yield CognitivePart(n.iffalse, "else", 1, nested)
        if not isinstance(n.iffalse, c_ast.Goto):
            yield from _parts(n.iffalse, nest + 1, None, nested)
