"""Pieces renamed by a caller's callback (:func:`named`)."""

from __future__ import annotations

import re

from pycparser import c_ast

from . import front
from . import query as q

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def named(functions, parent, name, taken=frozenset()):
    """``functions`` (``FuncDef``, as :func:`~.reduce.reduce_function` returns them) with each
    ``static`` piece other than ``parent`` renamed to ``name(parent, piece)``, each call of it
    too, where that gives an identifier no other function or name of ``taken`` has; renamed
    in place, so each node keeps its identity and ``coord``."""
    used = set(taken) | {f.decl.name for f in functions}
    new = {}
    for f in functions:
        old = f.decl.name
        if old == parent or "static" not in f.decl.storage:
            continue
        want = name(parent, f)
        if want is None or want == old or not IDENTIFIER.fullmatch(want) or want in used:
            continue
        used.add(want)
        new[old] = want
    for f in functions:
        if f.decl.name in new:
            _rename(f.decl, new[f.decl.name])
        for n in q.walk(f.body):
            if isinstance(n, c_ast.FuncCall) and q.callee(n) in new:
                n.name.name = new[n.name.name]
    return functions


def _rename(decl, name):
    """Declaration ``decl`` of a function, and its declarator, named ``name``."""
    decl.name = name
    front.named(decl.type, name)
