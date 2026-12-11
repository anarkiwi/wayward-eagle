"""The statements of a block as clang counts them (:func:`groups`) and their repeated runs,
for ``duplicate-code`` (docs/census.md)."""

from __future__ import annotations

from typing import NamedTuple

from pycparser import c_ast

#: The labels a chain of ``case`` labels holds.
LABELS = (c_ast.Case, c_ast.Default)


#: The fewest statements a repeated sequence holds.
SEQUENCE = 2


def tail_call(sts):
    """Whether ``sts`` is one call and a ``return;``: the call of code shared by its callers,
    not a copy of it."""
    return (
        len(sts) == 2
        and isinstance(sts[0], c_ast.FuncCall)
        and isinstance(sts[1], c_ast.Return)
        and sts[1].expr is None
    )


class Chain(NamedTuple):
    """A chain of ``case`` labels and the statement under the last, one statement to clang."""

    labels: list
    first: object


def groups(items, unit):
    """``items`` as clang's statements: each run of declarations one declaration statement
    declares a ``DeclList``, and each chain of labels with its first statement a
    :class:`Chain`, the statements after it items of their own."""
    out, last, chained = [], None, False
    for st in items:
        info = unit.sema.get(st)
        group = info.group if isinstance(st, c_ast.Decl) and info is not None else None
        if group is not None and group == last:
            out[-1].decls.append(st)
            continue
        last = group
        if group is not None:
            out.append(c_ast.DeclList([st]))
            unit.sema[out[-1]] = info
        elif isinstance(st, LABELS):
            if chained:
                out[-1].labels.append(st)
            else:
                out.append(Chain([st], None))
            chained = not st.stmts
            if st.stmts:
                out[-1] = out[-1]._replace(first=st.stmts[0])
                out += groups(st.stmts[1:], unit)
        else:
            out.append(st)
    return out


def common_run(a, ia, b, ib, one):
    """The length of the common run of ``a`` from ``ia`` and ``b`` from ``ib`` (``one`` when
    they are one list, the run ending before ``ib``), 0 when it extends back past either."""
    if ia and ib and a[ia - 1] == b[ib - 1]:
        return 0
    end = min(len(a) - ia, len(b) - ib, ib - ia if one else len(b))
    size = 0
    while size < end and a[ia + size] == b[ib + size]:
        size += 1
    return size
