"""Locations and controlling bodies for cognitive complexity contributions."""

from pycparser import c_parser

from wayward_eagle.c import query as q


def _body(source):
    return c_parser.CParser().parse(f"void f(void) {{ {source} }}").ext[0].body


def test_branch_chain_and_jump_arms():
    """Only a braced jump scores separately, and else-if does not deepen the chain."""
    body = _body("while (a) if (b) goto end; else if (c) { goto end; } else goto end; end:;")
    loop = body.block_items[0]
    first, second = loop.stmt, loop.stmt.iffalse
    assert list(q.cognitive_parts(body)) == [
        (loop, "while", 1, ()),
        (first, "if", 2, (loop,)),
        (second, "else-if", 1, (loop,)),
        (second.iftrue.block_items[0], "goto", 1, (loop, second)),
        (second.iffalse, "else", 1, (loop, second)),
    ]
    assert q.cognitive(body) == 6


def test_headers_and_nested_bodies():
    """Headers share the outer nesting, while evaluated arms gain a level."""
    body = _body("for (; a && b;) switch (c ? d : e) { case 0: do x++; while (a || b); }")
    loop = body.block_items[0]
    switch = loop.stmt
    repeat = switch.stmt.block_items[0].stmts[0]
    assert list(q.cognitive_parts(body, nest=1)) == [
        (loop, "for", 2, ()),
        (loop.cond, "&&", 1, ()),
        (switch, "switch", 3, (loop,)),
        (switch.cond, "ternary", 3, (loop,)),
        (repeat, "do-while", 4, (loop, switch)),
        (repeat.cond, "||", 1, (loop, switch)),
    ]
    assert q.cognitive(body, nest=1) == 14


def test_logical_sequence_through_arms_and_call_boundary():
    """A call starts its own logical sequence, even in an existing chain."""
    expr = _body("a ? (b && c) : (g(d && e) || x);").block_items[0]
    no = expr.iffalse
    assert list(q.cognitive_parts(expr, logic="&&")) == [
        (expr, "ternary", 1, ()),
        (no, "||", 1, (expr,)),
        (no.left.args.exprs[0], "&&", 1, (expr,)),
    ]
    assert q.cognitive(expr, logic="&&") == 3


def test_empty_and_unscored_constructs():
    """A type bound does not contribute a computed expression."""
    assert not list(q.cognitive_parts(None))
    assert not list(q.cognitive_parts(_body("int values[x ? 1 : 2];")))
