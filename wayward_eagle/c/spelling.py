"""How C source spells what clang parsed: macros standing for whole expressions, the
language standard, and a parameter list's types."""

from __future__ import annotations

import copy
import re

from pycparser import c_ast, c_generator

from . import query as q

#: The statements a macro's name never stands for: the name is printed for expressions.
STATEMENTS = (*q.LOOPS, *q.JUMPS, c_ast.If, c_ast.Switch, c_ast.Compound, c_ast.Label) + (
    c_ast.Case,
    c_ast.Default,
    c_ast.EmptyStatement,
    c_ast.Decl,
    c_ast.DeclList,
)
#: The predefined macros naming when and where a file is compiled: no ``#define`` spells
#: them, and their value is the build's, so each is printed by its name.
BUILTIN_MACROS = frozenset({"__DATE__", "__TIME__", "__TIMESTAMP__", "__FILE__", "__BASE_FILE__"})

#: The compiler flags selecting a C standard before C99.
C89 = frozenset(
    {"-ansi", "-std=c89", "-std=c90", "-std=gnu89", "-std=gnu90"}
    | {"-std=iso9899:1990", "-std=iso9899:199409"}
)


def types_of(params):
    """The C of parameter list ``params``'s types, without their names or an ellipsis."""
    if params is None:
        return None
    out = []
    for x in params.params:
        if isinstance(x, c_ast.EllipsisParam):
            continue
        t = copy.deepcopy(x.type)
        d = t
        while not isinstance(d, c_ast.TypeDecl):
            d = d.type
        d.declname = None
        out.append(c_generator.CGenerator().visit(c_ast.Typename(None, [], None, t)))
    return out


def whole_definition(text, name, first, last):
    """Whether the tokens from offset ``first`` to the token ``last`` (offset and length) of
    ``text`` are the whole replacement list of object-like macro ``name`` (but parentheses
    around it): the first begins the ``#define`` of ``name`` and the last ends that line."""
    start = text.rfind(b"\n", 0, first) + 1
    head = re.fullmatch(rb"\s*#\s*define\s+(\w+)\s+(\(\s*)*", text[start:first])
    end = text.find(b"\n", last[0])
    rest = text[last[0] + last[1] : len(text) if end < 0 else end]
    rest = re.sub(rb"/\*.*?\*/|//.*", b"", rest)
    if head is None or head.group(1).decode() != name or rest.rstrip().endswith(b"\\"):
        return False
    if text.rfind(b"\n", 0, last[0]) + 1 != start:
        return False
    opened = head.group(0).count(b"(")
    return re.fullmatch(rb"(\s*\))*\s*", rest) is not None and rest.count(b")") == opened
