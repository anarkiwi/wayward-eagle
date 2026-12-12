"""Volatile objects, each access to which C counts as behaviour (C11 5.1.2.3p6): every
rewrite asks :func:`named` or :func:`touches` before moving, merging or dropping an access.
A name is volatile when its declared type :func:`involves` ``volatile``, or the reducer's
:func:`scope` for the function holds it (clang's canonical types: :func:`unit_names`)."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar

from pycparser import c_ast

from . import query as q

_NAMES = ContextVar("volatile_names", default=frozenset())


def spelled(tree):
    """Whether type tree ``tree`` spells ``volatile`` at any level."""
    if tree is None:
        return False
    return any(
        "volatile" in [*(getattr(n, "quals", None) or ()), *(getattr(n, "dim_quals", None) or ())]
        for n in q.walk(tree)
    )


def _tag(n):
    """The key :func:`kinds` gives a type name node: a typedef's name, ``struct S``,
    ``union U``; None for others."""
    if isinstance(n, c_ast.IdentifierType):
        return " ".join(n.names)
    if isinstance(n, (c_ast.Struct, c_ast.Union)) and n.name:
        return f"{type(n).__name__.lower()} {n.name}"
    return None


def involves(tree, known=None):
    """Whether accessing an object of type tree ``tree``, or what it points to or holds,
    may be a volatile access: it spells ``volatile`` or names one of ``known`` (by default
    the current :func:`scope`'s), a typedef or tag as :func:`kinds` gives them."""
    if tree is None:
        return False
    known = _NAMES.get() if known is None else known
    return spelled(tree) or any(_tag(n) in known for n in q.walk(tree))


def kinds(ast):
    """The typedef names and ``struct``/``union`` tags (``struct S``) of ``c_ast`` tree
    ``ast`` whose types :func:`involves` ``volatile``, through each other."""
    defs = []
    for n in q.walk(ast):
        if isinstance(n, c_ast.Typedef):
            defs.append((n.name, n.type))
        elif isinstance(n, (c_ast.Struct, c_ast.Union)) and n.name and n.decls:
            defs.append((_tag(n), c_ast.ExprList(list(n.decls))))
    out = set()
    while True:
        more = {k for k, t in defs if k not in out and involves(t, out)}
        if not more:
            return frozenset(out)
        out |= more


def unit_names(unit, fd=None):
    """The names of ``unit``'s file-scope variables, and of function ``fd``'s, whose accesses
    may be volatile (clang's type spells ``volatile`` or one of :func:`kinds`), and those
    kinds."""
    known = kinds(unit.ast)
    mine = None if fd is None else unit.info(fd.decl).ref
    words = r"\b(" + "|".join(["volatile", *map(re.escape, sorted(known))]) + r")\b"
    out = set()
    for sym in unit.symbols.values():
        if sym.kind not in ("VarDecl", "ParmVarDecl") or sym.function not in (None, mine):
            continue
        spelling = f"{sym.type.canon} {sym.type.qual}" if sym.type is not None else ""
        if re.search(words, spelling):
            out.add(sym.name)
    return frozenset(out) | known


def declared(fd, outer=None, known=frozenset()):
    """The names among function ``fd``'s parameters and locals and ``outer``'s file-scope
    objects whose types :func:`involves` ``volatile`` (``known`` as that takes it)."""
    args = fd.decl.type.args if isinstance(fd.decl.type, c_ast.FuncDecl) else None
    decls = [
        (n.name, n.type)
        for n in [*q.walk(fd.body), *(args.params if args else ())]
        if isinstance(n, c_ast.Decl) and n.name
    ]
    decls += [(v, t) for v, t in (outer or {}).items() if not isinstance(t, c_ast.FuncDecl)]
    known = _NAMES.get() | frozenset(known)
    return frozenset(v for v, t in decls if involves(t, known))


@contextmanager
def scope(names=frozenset()):
    """Within it, ``names`` (variables, and typedefs and tags as :func:`kinds` gives them)
    are volatile, beside those already so."""
    token = _NAMES.set(_NAMES.get() | frozenset(names))
    try:
        yield
    finally:
        _NAMES.reset(token)


def named(v, *maps):
    """Whether variable ``v`` is volatile: the current :func:`scope` holds it, or its type
    tree in the first of ``maps`` (``{name: type tree}``) holding it :func:`involves` it."""
    if v in _NAMES.get():
        return True
    for m in maps:
        if m and v in m:
            return involves(m[v])
    return False


def passes(names):
    """Whether any of variable ``names`` is volatile (:func:`named`): such a variable is
    never passed to or returned from a piece, which would add accesses."""
    return any(map(named, names))


def touches(e, *maps):
    """Whether evaluating expression ``e`` may access a volatile object: it names a variable
    :func:`named` volatile (``maps`` as that takes them) or spells a type that
    :func:`involves` it (a cast, a compound literal)."""
    if e is None:
        return False
    for n in q.walk(e):
        if isinstance(n, c_ast.ID) and named(n.name, *maps):
            return True
        if isinstance(n, c_ast.Typename) and involves(n.type):
            return True
    return False
