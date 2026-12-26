"""The rewrites over ``c_ast``, on C parsed by clang; then whole functions and files."""

import pytest

from pycparser import c_ast

from conftest import HEAD, LOCAL, behaves, deep, own
from wayward_eagle.c import listflow as flow, front, outline, printer as render, stmt
from wayward_eagle.c import query as q
from wayward_eagle.c import extract as ex
from wayward_eagle.c import reduce as r


def test_a_label_no_local_crosses_cuts_the_body(cc):
    """What follows a label no local is used across and no goto crosses is a section."""
    body = cc.items("v1 = p; if (v1) goto L1; w(v1); L1:; v2 = p;")
    got = r.sections(body, LOCAL)
    (lab, first), (end, last) = got[0], got[-1]
    assert len(got) == 2
    assert (lab, end) == ("L1", None)
    assert cc.text(first) == cc.text(cc.items("v1 = p; if (v1) goto L1; w(v1); L1:;")[:-1])
    assert cc.same(last, "v2 = p;")


def test_a_local_used_across_a_label_keeps_one_section(cc):
    """A local read after the label it is set before keeps the body whole."""
    body = cc.items("v1 = p; L1:; w(v1);")
    assert len(r.sections(body, LOCAL)) == 1


def test_a_parameter_stored_before_a_label_and_read_after_it_keeps_one_section(cc):
    """Each section takes the function's own arguments, so none may read what another stored."""
    stored = cc.items("if (p) { p = q; } if (q) goto L1; x(); L1:; w(p);")
    assert len(r.sections(stored, set(), params=["p"])) == 1
    dead = cc.items("p = q; w(p); if (q) goto L1; x(); L1:; y();")
    assert len(r.sections(dead, set(), params=["p"])) == 2
    read = cc.items("w(p); if (q) goto L1; x(); L1:; w(p);")
    assert len(r.sections(read, set(), params=["p"])) == 2


def test_a_fall_into_a_case_before_a_label_keeps_one_section(cc):
    """A section whose exits include a fall into the next case is not cut off."""
    body = cc.items(
        "switch (p) { case 1: x(); __attribute__((fallthrough)); case 2: y(); } L1:; z();"
    )
    assert len(r.sections(body, set())) == 1


def test_a_goto_past_the_label_keeps_one_section(cc):
    """A goto from before a label to one after it, or back, keeps the body whole."""
    past = cc.items("if (p) goto L2; L1:; x(); L2:; y();")
    back = cc.items("L0:; x(); L1:; if (p) goto L0;")
    got = r.sections(past, set())
    assert len(got) == 2 and got[0][0] == "L2"
    assert len(r.sections(back, set())) == 1


def test_gotos_to_the_label_ending_a_section_return(cc):
    """Each goto to the label ending a section, nested ones included, is a return."""
    body = cc.items("if (p) goto L1; else goto L9; L1:; L9:;")[:1]
    got = r.returning_at(body, "L1")
    assert cc.text(got) == "{ if (p) { return; } else { goto L9; } }"


def test_a_last_if_is_a_guard_where_that_costs_less(cc):
    """A function's last ``if`` returns first where that lowers the cost; of one with an
    ``else``, the arm with more nested control after it; one holding none stays."""
    got = r.guarded(cc.items("x(); if (p) { z(); if (q) { y(); } }"))
    assert cc.same(got, "x(); if (!p) { return; } z(); if (q) { y(); }")
    both = cc.items("if (p) { x(); } else { if (q) { y(); if (q) { y(); } } }")
    assert cc.same(
        r.guarded(both), "if (p) { x(); return; } if (!q) { return; } y(); if (q) { y(); }"
    )
    flat = cc.items("if (p) { x(); }")
    assert cc.text(r.guarded(flat)) == cc.text(flat)


def test_an_arm_leaving_first_is_the_lighter(cc):
    """An ``if`` whose arm returns before the rest leaves first by the rest when its arm
    holds more nested control."""
    got = r.guarded(cc.items("if (p) { x(); if (q) { y(); } return; } z();"))
    assert cc.same(got, "if (!p) { z(); return; } x(); if (q) { y(); } return;")


def test_costs_follow_the_cognitive_complexity_rules(cc):
    """An ``if`` costs one plus its depth, an ``else if`` and an ``else`` one, a ``goto`` one."""
    chain = cc.items("if (p) { goto L1; } else if (q) { x(); } else { y(); } L1:;")[:1]
    assert stmt.cost(chain) == 1 + 1 + 1 + 1
    assert stmt.cost(cc.items("if (p) { if (q) { } }"), 2) == (1 + 2) + (1 + 3)


def test_an_else_ending_in_a_jump_is_tested_first(cc):
    """An ``if`` whose ``else`` ends in a jump and whose ``then`` does not tests the other
    way, nested ones included; one whose ``then`` jumps stays."""
    got = r.flattened(cc.items("if (p) { x(); if (q) { y(); } else { return; } } else { return; }"))
    assert cc.same(got, "if (!p) { return; } x(); if (!q) { return; } y();")
    kept = cc.items("if (p) { return; } else { return; }")
    assert cc.text(r.flattened(kept)) == cc.text(kept)


def test_a_loop_body_ending_in_an_if_continues(cc):
    """A loop body's last ``if`` holding nested control continues the loop when its
    condition fails; inside a ``switch`` arm the jumping arm leads."""
    got = r.flattened(cc.items("for (;;) { x(); if (p) { y(); if (q) { w(1); } } }"))
    assert cc.same(got, "for (;;) { x(); if (!p) { continue; } y(); if (q) { w(1); } }")
    sw = cc.items("switch (k) { case 1: if (p) { if (q) { w(1); } } else { return; } }")
    assert "case 1: { if (!p) { return; }" in cc.text(r.flattened(sw))


def test_a_label_the_rest_of_a_function_follows_is_a_tail(cc):
    """From the last top-level label back, each label nothing jumps back before starts a
    tail taking the variables it reads before setting them."""

    def make(t, ps):
        return stmt.call(f"t_{t}", ps)

    body = cc.items("v1 = p; v2 = p; if (p) goto L2; L1:; v2 = v1; L2:; w(v2);")
    head, chain = r.tails(body, LOCAL, make)
    assert cc.text(head) == cc.text(cc.items("v1 = p; v2 = p; if (p) goto L2; L2:;")[:-1])
    assert [(lab, ps) for lab, _, ps in chain] == [("L1", ["v1"]), ("L2", ["v2"])]
    assert cc.text(chain[0][1]) == "{ v2 = v1; }"
    back = cc.items("L1:; x(); if (p) goto L1;")
    assert r.tails(back, set(), make) == (back, [])


def test_a_function_above_the_threshold_has_its_deepest_saving_block_extracted(cc):
    """Above the threshold, the block that saves the most moves to a function of the
    variables it reads that are used outside it; under it nothing moves."""
    items = cc.items("v1 = p; if (p) { " + deep(6, "w(v1);") + " }")
    got, temps = r.extracted("f", ["p"], items, r.Function(["p"], LOCAL | {"p"}, True))
    assert stmt.cost(items) > ex.THRESHOLD >= stmt.cost(got[0].items) and not temps
    assert sum(stmt.cost(x.items) for x in got) < stmt.cost(items)
    assert [(x.name, x.args, x.ret) for x in got[1:]] == [("f_x1", ["v1"], None)]
    assert "f_x1(v1);" in cc.text(got[0].items)
    small = cc.items("if (p) { " + deep(2, "x();") + " }")
    out, temps = r.extracted("g", [], small, r.Function([], set(), True))
    assert len(out) == 1 and out[0].items is small and not temps


def test_a_block_leaving_early_returns_its_exit(cc):
    """A block leaving by one kind of exit returns whether it took it; by several, a status
    its call stores and tests per exit; a return after a call that never returns is none."""

    def traps(st):
        return isinstance(st, c_ast.FuncCall) and st.name.name == "trap"

    fn = r.Function([], set(), True, traps)
    one, _ = r.extracted("f", [], cc.items("if (p) { " + deep(6, "x(); return;") + " } y();"), fn)
    assert one[1].ret == "status" and "return 1;" in cc.text(one[1].items)
    assert "if (f_x1()) { return; }" in cc.text(one[0].items)
    two = cc.items("for (;;) { if (p) { " + deep(6, "if (q) { break; } else { return; }") + " } }")
    got, temps = r.extracted("f", [], two, fn)
    assert temps == {"f_x1_k"} and got[1].ret == "status"
    trapped, _ = r.extracted(
        "f", [], cc.items("if (p) { " + deep(6, "trap(1); return;") + " } y();"), fn
    )
    assert trapped[1].ret is None


def test_a_block_setting_a_variable_used_after_returns_it(cc):
    """A block setting one variable used after it returns it, its call assigning it, and
    takes it too when some path through it leaves it unset; one that also leaves early,
    falls into the next case, or that a goto crosses, stays."""
    fn = r.Function([], LOCAL, True)
    got, _ = r.extracted("f", [], cc.items("if (p) { " + deep(6, "v1 = p;") + " } w(v1);"), fn)
    assert got[1].ret == "v1" and cc.text(got[1].items).endswith("return v1; }")
    assert "v1 = f_x1(v1);" in cc.text(got[0].items)
    every = cc.items("if (p) { v1 = q; x(); } w(v1);")
    chunk = stmt.children(every[0])[0]
    rest = ex.Rest.of(stmt.swap(every, chunk, []))._replace(graph=flow.Graph(every))
    site, piece, _ = ex._extraction("f_x1", chunk, rest, fn)  # pylint: disable=protected-access
    assert cc.text(site) == "{ v1 = f_x1(); }" and piece.args == []
    both = cc.items("if (p) { " + deep(6, "v1 = p; return;") + " } w(v1);")
    fall = cc.items(
        "switch (k) { case 1: if (p) { "
        + deep(6, "x();")
        + " } __attribute__((fallthrough)); case 2: x(); }"
    )
    entered = cc.items("if (p) { " + deep(6, "L1:; x();") + " } goto L1;")
    left = cc.items("if (p) { " + deep(6, "x(); goto L1;") + " } L1:;")
    for items in (both, entered, left):
        assert len(r.extracted("f", [], items, fn)[0]) == 1
    assert len(r.extracted("f", [], fall, fn)[0]) <= 2
    assert all("fallthrough" not in cc.text(x.items) for x in r.extracted("f", [], fall, fn)[0][1:])


def test_a_function_reduces_to_sections_tails_and_extractions(cc):
    """A function returning nothing: its independent sections called in turn, a section's
    tail a function its gotos call."""
    body = cc.items(
        "v1 = p; if (v1) goto L1; w(v1); L1:; x(); L2:; v2 = p; if (v2) goto L3; w(v2);"
        " L3:; w(v2 + 1);"
    )
    pieces, secs, temps = r.reduced(body, "f", r.Function(["p"], LOCAL, True))
    assert secs == ["f_1", "f_2", "f_3"] and not temps
    assert [x.name for x in pieces] == ["f_1", "f_2", "f_3", "f_3_L3"]
    tail = {x.name: x for x in pieces}["f_3_L3"]
    assert tail.args == ["p", "v2"] and cc.text(tail.items) == "{ w(v2 + 1); }"
    kept, one, _ = r.reduced(
        cc.items("return 0;", "int g2(void)"), "g", r.Function([], set(), False)
    )
    assert one == ["g"] and len(kept) == 1 and kept[0].ret == "status"


def test_assignment_comes_before_every_read_on_every_path(cc):
    """Set before every read when each path sets it first: through both arms of an ``if``,
    not one, nor across a label; a switch with a default setting it in every arm."""
    both = cc.items("if (p) { v1 = p; } else { v1 = q; } w(v1);")
    one = cc.items("if (p) { v1 = p; } w(v1);")
    past = cc.items("v1 = p; L1:; w(v1);")
    loop = cc.items("while (v1) { v1 = p; }")
    sw = cc.items("switch (k) { default: v1 = p; } w(v1);")
    trapped = cc.items("if (p) { trap(1); } else { v1 = p; } w(v1);")
    assert stmt.assigned_first(both, "v1") and not stmt.assigned_first(one, "v1")
    assert not stmt.assigned_first(past, "v1") and not stmt.assigned_first(loop, "v1")
    assert stmt.assigned_first(sw, "v1")

    def stops(st):
        return isinstance(st, c_ast.FuncCall) and st.name.name == "trap"

    assert not stmt.assigned_first(trapped, "v1")
    assert stmt.assigned_first(trapped, "v1", stops)


def test_loops_and_switches_cost_one_plus_their_depth(cc):
    """A loop or ``switch`` costs one plus its depth, its body one level deeper."""
    loop = cc.items("for (;;) { if (p) { x(); } }")
    sw = cc.items("switch (k) { case 1: for (;;) { if (p) { x(); } } }")
    assert stmt.cost(loop) == 1 + 2 and stmt.cost(sw, 1) == 2 + 3 + 4


def test_writes_include_assignments_inside_expressions(cc):
    """A variable set inside a loop's condition or a comma expression is written, as an
    assigned, incremented or compound-assigned one is; a comparison writes nothing."""
    items = cc.items(
        "v3 = p; do { } while ((v1 > 2) && (v1 = v1 - 1, v2 = v2 - 1, 1));"
        " if (v4 == 1 && v5 <= 2) { w(v6 >= 1); } v4++; v5 += 1;"
    )
    assert stmt.writes(items) == {"v1", "v2", "v3", "v4", "v5"}
    assert stmt.reads_in(items) == {"p", "v1", "v2", "v4", "v5", "v6"}
    fn = r.Function([], LOCAL, True)
    got, _ = r.extracted(
        "f",
        [],
        cc.items("if (p) { " + deep(6, "do { } while (v1 && (v1 = v1 - 1, 1));") + " } w(v1);"),
        fn,
    )
    assert got[1].ret == "v1"


def test_a_block_reading_a_parameter_takes_it(cc):
    """A block reading a parameter nothing else reads still takes it."""
    fn = r.Function(["v1"], LOCAL, True)
    got, _ = r.extracted("f", ["v1"], cc.items("if (p) { " + deep(6, "w(v1);") + " }"), fn)
    assert got[1].args == ["v1"]


def test_an_exit_going_where_the_block_ends_is_its_end(cc):
    """A ``continue`` out of a loop body, a ``break`` out of a case body and a ``return``
    from the last arm of a function returning nothing go where falling off the block does."""
    fn = r.Function([], set(), True)
    body = cc.items("for (;;) { " + deep(6, "if (q) { continue; } x();") + " }")
    got, temps = r.extracted("f", [], body, fn)
    assert got[1].ret is None and not temps and "f_x1();" in cc.text(got[0].items)
    case = cc.items("switch (p) { case 1: " + deep(6, "if (q) { break; } x();") + " }")
    assert r.extracted("f", [], case, fn)[0][1].ret is None
    last = cc.items("y(); if (p) { " + deep(6, "if (q) { return; } x();") + " }")
    assert r.extracted("f", [], last, fn)[0][1].ret is None
    early = cc.items("if (p) { " + deep(6, "if (q) { return; } x();") + " } y();")
    assert r.extracted("f", [], early, fn)[0][1].ret == "status"


def test_extraction_outputs_are_what_runs_after_reads(cc):
    """A variable a block sets is an output only when live on leaving it: not when only
    statements before it read it, nor when each iteration of a loop around it sets it
    first; a read in the next iteration makes it one."""
    fn = r.Function([], LOCAL, True)
    got, _ = r.extracted(
        "f", [], cc.items("v1 = 0; if (p) { " + deep(6, "v1 = p; w(v1);") + " } y();"), fn
    )
    assert got[1].ret is None
    looped = cc.items("for (;;) { v1 = 0; if (p) { " + deep(6, "v1 = p; w(v1);") + " } }")
    assert [x.ret for x in r.extracted("f", [], looped, fn)[0][1:]] == [None]
    carried = cc.items("for (;;) { w(v1); if (p) { " + deep(6, "v1 = p; w(v1);") + " } }")
    assert [x.ret for x in r.extracted("f", [], carried, fn)[0][1:]] == ["v1"]


def render_all(fs, unit=None):
    """The formatted C of ``fs``."""
    return render.render(r.prototypes(fs) + fs, unit.macros if unit else None)


def test_reduce_function_declares_each_piece_and_keeps_its_signature(cc):
    """A reduced function keeps its own declaration last and voids the parameters it
    ignores; its pieces are static, take no parameter they ignore, and declare the locals
    they use where they are set."""
    f = cc.fn(
        "int v1 = p; if (v1) goto L1; w(v1); L1:; int v2 = q; if (v2) { "
        + deep(6, "w(v2);")
        + " }",
        "static void f(int a)",
    )
    got = r.reduce_function(f)
    assert got[-1].decl is f.decl and len(got) > 2
    text = render_all(got)
    assert "static void f_1(void);" in text and "(void)a;" in text and "f_1();" in text
    assert "int v1 = p;" in text


def test_reduce_function_leaves_locals_that_cannot_move(cc):
    """A function with a static or array local, or one whose address is taken, stays."""
    for body in ("static int s = 1; w(s);", "int a[2] = {1, 2}; w(a[0]);", "int v = 1; w(*&v);"):
        f = cc.fn(body)
        assert r.reduce_function(f) == [f]


def test_switch_arms_fall_through_as_written(cc):
    """An arm falling into the next still does once rendered; an arm whose ``break`` an
    extraction ends keeps leaving the switch."""
    f = cc.fn(
        "switch (k) { case 1: x(); case 2: y(); break; case 3: "
        + deep(7, "w(1);")
        + " break; default: z(); }"
    )
    text = render_all(
        r.reduce_function(f, status=c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"])))
    )
    assert "__attribute__((fallthrough));" in text
    body = text[text.index("case 3:") :]
    assert body.index("break;") < body.index("default:")


def test_reduce_unit_replaces_only_what_changes(cc, tmp_path):
    """The file's text outside the reduced functions is as written, macros by name."""
    path = tmp_path / "u.c"
    path.write_text(
        "#define K 3\nvoid w(int);\nint p, c0, c1, c2, c3, c4, c5, c6;\n/* kept */\n"
        "void f(void) { if (p) { " + deep(7, "w(K);") + " } }\n",
        encoding="utf-8",
    )
    unit = front.load(path)
    out = r.reduce_unit(unit)
    assert out.startswith(
        "#define K 3\nvoid w(int);\nint p, c0, c1, c2, c3, c4, c5, c6;\n/* kept */\n"
    )
    assert "w(K);" in out and "if (!p) {" in out
    assert r.reduce_unit(unit, functions=set()) == path.read_text(encoding="utf-8")
    del cc


def test_declare_places_each_local_where_it_is_set(cc):
    """A local set before each read in one arm is declared there; one read across arms is
    declared at the list's start; one first set by a statement is initialized there."""
    types = {v: c_ast.TypeDecl(None, [], None, c_ast.IdentifierType(["int"])) for v in LOCAL}
    items = cc.items(
        "if (p) { v1 = p; w(v1); } else { v2 = 1; } if (q) { v2 = 2; } w(v2); v3 = 3; w(v3);"
    )
    got = cc.text(r.declare(items, types))
    assert "if (p) { int v1 = p;" in got and got.startswith("{ int v2;") and "int v3 = 3;" in got


def test_a_const_local_keeps_const_only_with_its_one_store_as_initializer(cc, tmp_path):
    """A ``const`` local whose one store initializes its declaration stays ``const``; one
    declared apart from its store, as before a label it is read after, or stored twice, is
    not, so the reduced program still builds and behaves the same."""
    const = {v: c_ast.TypeDecl(None, ["const"], None, c_ast.IdentifierType(["int"])) for v in LOCAL}
    items = cc.items("v1 = p; w(v1); v2 = q; L1:; w(v2); if (p) { v3 = 1; } else { v3 = 2; }")
    got = cc.text(r.declare(items, const))
    assert "const int v1 = p;" in got and got.startswith("{ int v2; int v3;")
    twice = cc.text(r.declare(cc.items("v4 = p; w(v4); v4 = q; w(v4);"), const))
    assert twice.startswith("{ int v4 = p;")
    src = "void f(void) { int *const v1 = &p; const int v2 = q; "
    src += "L1: w(*v1 + v2); if (p) { p = 0; goto L1; } }"
    assert "const v1 = &p;" not in own(behaves(tmp_path, src))


def test_negation_turns_comparisons_round(cc):
    """``!`` is removed, a comparison turned round, anything else negated."""
    (st,) = cc.items("if ((p < q) && !(p == 1)) { }")
    a, b = st.cond.left, st.cond.right
    assert render.text(stmt.negate(a)) == "p >= q"
    assert render.text(stmt.negate(b)) == "p == 1"
    assert render.text(stmt.negate(st.cond)).startswith("!(")


def test_any_coord_is_carried_and_never_compared(cc):
    """Statements may carry any object as ``coord`` (one neither hashable nor comparable):
    the reduced function renders as with plain coords and keeps them on what it moves."""

    class Mark:  # pylint: disable=too-few-public-methods
        """A provenance no rewrite may compare or hash."""

        __hash__ = None

        def __eq__(self, other):
            raise AssertionError("coord compared")

    src = "uint8_t v = 2; if (p) { x(); w(1); } else { y(); w(1); } for (;;) { w(v);"
    f = cc.fn(src + " if (v == 0) break; v = v - 1; }")
    plain = render_all(r.reduce_function(f))
    marks = set()
    for n in walk_all(f):
        n.coord = Mark()
        marks.add(id(n.coord))
    got = r.reduce_function(f)
    assert render_all(got) == plain
    kept = {id(n.coord) for g in got for n in walk_all(g.body)}
    assert len(kept & marks) > 5


def walk_all(n):
    """``n`` and every node under it."""
    yield n
    for _, c in n.children():
        yield from walk_all(c)


def test_a_status_piece_calls_its_join(cc, tmp_path):
    """A block leaving early by a return, its site in an ``if`` arm, calls what follows the
    site: it returns nothing, its site is the call and a return, and the join's live variable
    is a parameter; the reduced C does what the original does. One in a loop, or whose join
    holds code its caller keeps for another path, stays a status."""
    fn = r.Function([], LOCAL, True)
    body = "v1 = p; if (q) { if (p) { " + deep(6, "x(); return;") + " } } w(v1);"
    pieces, _ = r.extracted("f", [], cc.items(body), fn)
    got = r.joined(pieces, fn)
    assert pieces[1].ret == "status" and got[1].ret is None
    assert got[1].args == ["v1"] and "w(v1); return;" in cc.text(got[1].items)
    assert "return 1;" not in cc.text(got[1].items)
    assert "f_x1(v1); return;" in cc.text(got[0].items)
    src = (
        "void f(void) { int v1 = p; if (q) { if (p) { " + deep(6, "x(); return;") + " } } w(v1); }"
    )
    behaves(tmp_path, src)
    looped = cc.items("for (;;) { if (p) { " + deep(6, "x(); return;") + " } y(); }")
    kept, _ = r.extracted("f", [], looped, fn)
    assert r.joined(kept, fn)[1].ret == "status"
    code = cc.items(body.replace("w(v1);", "v1 = v1 + 1; w(v1);"))
    kept, _ = r.extracted("f", [], code, fn)
    assert r.joined(kept, fn)[1].ret == "status"


def test_an_else_after_a_jump_follows_its_if(cc):
    """An ``if`` whose then arm ends in a jump loses its ``else``, the arm's statements after
    it, at every depth; an ``if`` falling through keeps its ``else``."""
    got = stmt.unelsed(cc.items("if (p) { x(); return; } else { y(); } z();"))
    assert cc.same(got, "if (p) { x(); return; } y(); z();")
    nested = stmt.unelsed(cc.items("if (q) { if (p) { return; } else { y(); } } w(k);"))
    assert cc.same(nested, "if (q) { if (p) { return; } y(); } w(k);")
    kept = cc.items("if (p) { x(); } else { y(); }")
    assert cc.same(stmt.unelsed(kept), "if (p) { x(); } else { y(); }")


def test_an_else_after_a_call_that_never_returns_follows_its_if(cc, tmp_path):
    """A then arm ending in a call ``stops`` holds ends like a jump: its ``else`` goes, the
    arm's statements after the ``if``, in :func:`~wayward_eagle.c.stmt.unelsed` and in a
    reduced function; without ``stops`` the ``else`` stays."""

    def stops(st):
        return isinstance(st, c_ast.FuncCall) and st.name.name == "trap"

    items = cc.items("if (p) { x(); trap(1); } else { y(); } z();")
    assert cc.same(stmt.unelsed(items, stops), "if (p) { x(); trap(1); } y(); z();")
    assert cc.same(stmt.unelsed(items), "if (p) { x(); trap(1); } else { y(); } z();")
    got = own(behaves(tmp_path, "void f(void) { if (p) { x(); trap(1); } else { y(); } w(q); }"))
    assert "else" not in got and "trap(1); } y(); w(q);" in got


def extract(*args):
    """The reducer's extraction of a block (``reduce._extraction``)."""
    return ex._extraction(*args)  # pylint: disable=protected-access


def test_a_block_every_path_of_which_leaves_one_way_is_called_then_left(cc):
    """A block every path through which leaves by one kind of exit (or ends in a call that
    never returns) becomes a function returning nothing, its call followed by that exit,
    so no path the compiler cannot see is dead follows the call; a block that may fall
    off its end keeps its tested call."""

    def traps(st):
        return isinstance(st, c_ast.FuncCall) and st.name.name == "trap"

    fn = r.Function([], set(LOCAL), True, traps)
    for body, want in (
        ("if (c0) { trap(1); } w(2); return;", "f_x1(); return;"),
        ("if (c0) { trap(1); return; } w(2); return;", "f_x1(); return;"),
        ("if (c0) { w(2); return; } w(3); break;", "if (f_x1()) { return; }"),
    ):
        items = cc.items(f"switch (p) {{ case 1: {body} default: w(4); break; }} w(5);")
        arm = stmt.arms(items[0])[0][1]
        rest = stmt.apart(items, arm, [])
        site, piece, _ = extract("f_x1", arm, rest, fn, frozenset({"break"}))
        assert cc.text(site) == cc.text(cc.items(want, "int f_x1(void); void f(void)")), body
        always = want.startswith("f_x1")
        assert (piece.ret is None) == always, body
        values = [n.expr for n in q.walk(stmt.braced(piece.items)) if isinstance(n, c_ast.Return)]
        assert all(v is None for v in values) == always, body


def test_an_argument_a_callee_never_reads_goes_and_its_dead_store_with_it(cc):
    """A parameter a piece never mentions goes, and its argument from each call; a store to
    a local passed only there is then dead and goes, its call kept, and the caller's own
    parameter, now unmentioned, goes in turn; a global passed keeps its store."""
    unit = cc.unit(
        "void e(int, int); int h(int); void g2(int);\n"
        "void f(int v1) { int v2; g2(v1); v1 = h(k); v2 = h(0); p = 1; e(v1, p); }"
    )
    items = r._normal(stmt.block(unit.functions[-1].body), {})  # pylint: disable=protected-access
    pieces = [
        r.Piece("f", ["v1"], items[:1]),
        r.Piece("g2", ["v1"], items[1:]),
        r.Piece("e", ["v1", "v2"], cc.items("x();")),
    ]
    got = {x.name: x for x in r.pruned(pieces, "f", LOCAL)}
    assert got["e"].args == [] and got["g2"].args == []
    assert cc.text(got["g2"].items) == "{ h(k); v2 = h(0); p = 1; e(); }"
    assert cc.text(got["f"].items) == "{ g2(); }"


def test_a_status_piece_extracts_blocks_that_leave_by_returning(cc):
    """In a function returning exit codes, a block every path of which returns is returned
    from its call; one returning a constant on some path takes it as an exit code."""
    fn = r.Function([], set(LOCAL), False, status=True)
    whole = cc.items("if (p) { if (q) { x(); return 1; } return 0; } y(); return 0;", "int f(void)")
    arm = stmt.children(whole[0])[0]
    site, piece, tmp = extract("f_x1", arm, stmt.apart(whole, arm, []), fn)
    assert cc.text(site) == "{ return f_x1(); }" and piece.ret == "status" and tmp is None
    assert cc.text(piece.items) == cc.text(arm)
    some = cc.items("if (p) { if (q) { return 2; } x(); } y(); return 0;", "int f(void)")
    arm = stmt.children(some[0])[0]
    site, piece, _ = extract("f_x1", arm, stmt.apart(some, arm, []), fn)
    assert cc.text(site) == "{ if (f_x1()) { return 2; } else { } }"
    assert cc.text(piece.items) == "{ if (q) { return 1; } else { } x(); return 0; }"
    plain = fn._replace(status=False)
    assert extract("f_x1", arm, stmt.apart(some, arm, []), plain) is None


def test_a_loop_body_cut_with_exit_codes_is_cut_again(tmp_path):
    """A loop body leaving the function early is cut to a piece returning exit codes, whose
    nested block leaving by return is cut in turn, also returning one; what runs is the same."""
    body = " ".join(
        [
            f"if (p) {{ {deep(5, 'if (q) { x(); return; } y();')} }}",
            f"if (k) {{ {deep(3, 'w(1);')} }}",
            f"if (c5) {{ {deep(3, 'w(2);')} }}",
        ]
    )
    src = f"void f(void) {{ for (int v1 = 0; v1 < 3; v1++) {{ w(v1); {body} z(); }} }}"
    got = behaves(tmp_path, src)
    assert "static int f_x1(int v1) {" in got and "static int f_x1_x1(void) {" in got
    assert "if (f_x1_x1()) {" in got


def test_a_long_function_is_cut_by_blocks_that_save_complexity(cc):
    """Under the threshold, a function longer than ``SIZE`` statements has each block that
    saves complexity extracted; one with none to extract stays whole."""
    block = "if (p) { if (q) { x(); y(); } }"
    items = cc.items("w(1); " * ex.SIZE + block * 3)
    assert stmt.cost(items) <= ex.THRESHOLD and stmt.size(items) > ex.SIZE
    got, _ = r.extracted("f", [], items, r.Function([], set(), True))
    assert len(got) == 4 and all(stmt.size(p.items) == 3 for p in got[1:])
    flat = cc.items("w(1); " * (ex.SIZE + 5))
    assert len(r.extracted("f", [], flat, r.Function([], set(), True))[0]) == 1


def test_statements_outside_a_long_functions_blocks_keep_them_extracted(cc):
    """Which blocks of a function longer than ``SIZE`` statements are extracted does not hang
    on the statements outside them: with one fewer before them, every block that saves
    complexity is still extracted, and no piece is longer nor the pieces costlier."""
    blocks = "if (p) { if (q) { x(); } } if (p) { if (q) { " + "y(); " * 12 + "} }"
    fn = r.Function([], set(), True)
    cut = {
        n: r.extracted("f", [], cc.items("w(1); " * n + blocks), fn)[0]
        for n in (ex.SIZE - 16, ex.SIZE - 15)
    }
    assert all(stmt.size(cc.items("w(1); " * n + blocks)) > ex.SIZE for n in cut)
    shorter, longer = cut[ex.SIZE - 16], cut[ex.SIZE - 15]
    assert [p.name for p in shorter] == [p.name for p in longer] == ["f", "f_x1", "f_x2"]
    assert max(stmt.size(p.items) for p in shorter) <= max(stmt.size(p.items) for p in longer)
    assert sum(stmt.cost(p.items) for p in shorter) <= sum(stmt.cost(p.items) for p in longer)


def test_a_tail_a_goto_skips_on_two_paths_is_called_and_the_label_goes(cc, tmp_path):
    """Code between a statement holding every goto to a label and the label, which would go
    on two paths, becomes a function called on each path falling to the label; the label
    goes and what follows it stays. A tail with a label, one goto outside the statement, or
    a label the function is cut into sections at keeps the label."""
    src = (
        "v2 = k; if (p) { w(1); } else { if (q) goto L1; w(2); }"
        " for (v1 = 0; v1 < 2; v1++) { w(k + v1); } L1:; w(v2);"
    )
    fn = r.Function([], set(LOCAL), True)
    got, pieces = outline.outlined(cc.items(src), "f", fn, extract)
    assert [p.name for p in pieces] == ["f_x1"] and not stmt.labels(got)
    assert cc.same(pieces[0].items, "for (v1 = 0; v1 < 2; v1++) { w(k + v1); }")
    cut = cc.items(src)
    assert outline.outlined(cut, "f", fn, extract, frozenset({"L1"})) == (cut, [])
    for kept in (
        "if (q) goto L1; w(2); L2:; x(); L1:; w(4);",
        "if (q) goto L1; w(2); if (p) goto L1; x(); L1:; w(4);",
    ):
        items = cc.items(kept)
        assert outline.outlined(items, "f", fn, extract) == (items, []), kept
    text = behaves(tmp_path, "void f(void) { int v1, v2; " + src + " }")
    assert "goto" not in text and "f_x1(" in text


def test_outlined_joins_stay_only_where_the_pieces_have_less_of_gotos_or_complexity(cc):
    """A function's joins are outlined where its pieces then hold fewer gotos or less
    cognitive complexity and more of neither, and the largest piece grows no longer; else
    the function is cut as it is."""
    fn = r.Function([], set(LOCAL), True)
    for src, kept in (
        ("if (p) { if (q) goto L1; w(2); } w(k + 1); L1:; w(4);", False),
        ("if (p) { if (q) goto L1; w(2); } else { w(6); } w(k + 1); L1:; w(4);", False),
        (
            "if (p) { if (q) goto L2; w(2); } else { if (k) goto L1; w(6); }"
            " w(k + 1); L1:; w(4); L2:; w(5);",
            True,
        ),
        (
            "if (p) { if (q) goto L2; w(2); } else { if (k) goto L1; w(6); }"
            " w(k + 1); L1:; w(4); w(41); w(42); w(k + 43); L2:; w(5);",
            False,
        ),
    ):
        items = cc.items(src)
        plain = r.reduced(items, "f", fn)[0]
        body, _, (pieces, _, _) = r.joins_outlined(items, "f", fn)
        names = [p.name for p in pieces]
        assert ("f_x1" in names) == kept, src
        if kept:
            assert not stmt.labels(body) & {"L1"}, src
            assert r.weight(pieces) < r.weight(plain), src
        else:
            assert body is items and names == [p.name for p in plain], src


def test_a_file_reading_its_own_line_numbers_is_left_as_written(tmp_path):
    """A file whose text expands ``__LINE__`` gives its layout meaning: reducing a function
    reprints it on other lines, which moves every later ``__LINE__``, so no function of it
    is reduced."""
    src = (
        "void f(void) {\n  if (p) {\n    if (q) {\n      x();\n    } else {\n      y();\n"
        "    }\n  } else {\n    z();\n  }\n}\nvoid h(void) { w(__LINE__); }\n"
    )
    got = behaves(tmp_path, src, "f(); h()")
    assert src in got


def test_a_macro_spelling_more_or_less_than_a_node_is_printed_expanded(tmp_path):
    """A node is printed as the object-like macro it expands from only where it spells the
    macro's whole replacement list (parentheses around it aside): a macro holding part of a
    statement, a call's head, the left operand of an operator, or ending in another macro
    with more of its own after it, is printed expanded."""
    src = (
        "#define F for (v = 0; v < 3;\n#define O w(\n#define V 1 + 2\n#define P (k + 1)\n"
        "#define E k\n#define U 1 + E ,\n"
        "void f(void) { int v;\n  if (p) { if (q) { x(); } else { y(); } } else { z(); }\n"
        "  F v++) { O v); }\n  w(V * 2); w(P); w((U 2));\n}\n"
    )
    got = behaves(tmp_path, src)
    assert "w(P)" in got and "F" not in own(got) and "O" not in own(got)


def test_a_unit_before_c99_declares_no_loop_counter_in_its_for(tmp_path):
    """Under a standard before C99 a ``for`` cannot declare its counter: the counter of a
    reduced loop is declared before it there, and in the ``for`` otherwise."""
    path = tmp_path / "loop.c"
    path.write_text(HEAD + "void f(void) { int v; if (p) { for (v = 0; v < 3; v++) { w(v); } } }\n")
    for args, inside in (((), True), (("-std=gnu89",), False)):
        unit = front.load(path, args=args)
        assert unit.c99 is inside
        got = r.reduce_unit(unit, functions={"f"})
        assert ("for (int v = 0;" in got) is inside, args
        assert ("for (v = 0;" in got) is not inside, args


def test_only_a_definition_spelled_in_the_file_and_called_as_declared_is_replaced(tmp_path):
    """A definition a macro spells, an old-style one called with another number of arguments
    or whose parameter its type promotes, one holding a directive or naming what a macro is
    defined for, stays as written: printed, it would not mean what it did. Another,
    old-style or holding ``#line``, is reduced."""
    arms = "if (p) { if (q) { x(); } else { y(); } } else { z(); }"
    src = (
        f"#define DEF(n) void n(void) {{ {arms} }}\nDEF(f)\n"
        f"int kr(a, b) int a, b; {{ {arms} return a; }}\n"
        f"void h(void) {{ {arms} }}\nint k2(void) {{ return kr(1); }}\n"
        f"int pc();\nint pc(a) char a; {{ {arms} return a; }}\n"
        f"int pi(a) int a; {{ {arms} return a; }}\n"
        f"void dr(void) {{ {arms}\n#define DR 1\n  w(DR); }}\n"
        f"void ln(void) {{ {arms}\n#line 7\n  w(1); }}\n"
        f"int mm(int a) {{ return a; }}\n#define mm mm(\nvoid sm(void) {{ {arms} w(mm 2)); }}\n"
    )
    path = tmp_path / "spliced.c"
    path.write_text(HEAD + src)
    unit = front.load(path, args=["-std=gnu89", "-Wno-error"])
    spliced = [f.decl.name for f in unit.functions if id(f) in r.spliceable(unit)]
    assert spliced == ["h", "k2", "pi", "ln"]
    got = r.reduce_unit(unit)
    assert "DEF(f)\nint kr(a, b) int a, b;" in got and "void h(void) {\n" in got


def test_a_reduced_function_keeps_the_build_time_macros_by_name(tmp_path):
    """``__TIME__`` and ``__DATE__`` are values of the build, not of the reduction: a reduced
    function prints them by name, so it compiles to what the original does when built."""
    src = "void f(void) { if (p) { if (q) { w(__TIME__[0]); } else { y(); } } else { z(); } }\n"
    path = tmp_path / "time.c"
    path.write_text(HEAD + src)
    got = r.reduce_unit(front.load(path))
    assert src not in got and "w(__TIME__[0]);" in got


def test_a_function_holding_a_construct_only_a_macro_spells_is_left_as_written(tmp_path):
    """A construct ``c_ast`` has no node for keeps its source text; spelled inside a macro
    (an imaginary literal from ``I``) it has none to print, so its function stays."""
    fn = (
        "void f(void) { _Complex double v = J * 2;\n"
        "  if (p) { if (q) { x(); } else { y(); } } else { w(__real__ v); } }\n"
    )
    path = tmp_path / "imag.c"
    path.write_text(HEAD + "#define J (__extension__ 1.0iF)\n" + fn)
    assert fn in r.reduce_unit(front.load(path))


def test_a_member_of_a_returned_struct_called_is_a_statement_of_its_own(tmp_path):
    """A call through a member of a struct a call returns is an expression clang wraps (its
    temporary, its cleanups): it reads as the expression, and as a statement ends in ``;``."""
    src = (
        "struct s { int n; struct s (*m)(void); };\n"
        "struct s mk(void) { struct s r = {k, mk}; k++; return r; }\n"
        "void f(void) { int v;\n  v = mk().m().n;\n  mk().m();\n"
        "  if (p) { if (q) { w(v); } else { y(); } } else { w(k); } }\n"
    )
    got = behaves(tmp_path, src)
    assert "mk().m();" in own(got)


@pytest.mark.parametrize(
    "fn",
    [
        "void f(void) { k = 5; w(k);\n  if (p) { if (q) { x(); } else { y(); } } else { z(); }\n"
        "  int v = k / 4;\n  long k = 0;\n  w(v + !k);\n}\n",
        "void f(void) { int v = 1;\n  if (p) { if (q) { int v = 2; w(v); } else { y(); } }"
        " else { z(); }\n  w(v);\n}\n",
        "void f(int a) {\n  if (p) { if (q) { int a = 2; w(a); } else { y(); } } else { z(); }\n"
        "  w(a);\n}\n",
    ],
    ids=["global", "outer-local", "parameter"],
)
def test_a_local_hiding_another_meaning_of_its_name_leaves_its_function(tmp_path, fn):
    """Locals are variables by name: one hiding a global the function also reads, an outer
    local or a parameter would become that one, so its function stays as written."""
    path = tmp_path / "hide.c"
    path.write_text(HEAD + fn)
    assert fn in r.reduce_unit(front.load(path))


def test_locals_of_one_name_in_scopes_apart_are_one_variable(tmp_path):
    """Two loops each declaring their own counter share it once reduced."""
    src = (
        "void f(void) {\n  for (int i = 0; i < 3; i++) { w(i); }\n"
        "  if (p) { if (q) { x(); } else { y(); } } else { z(); }\n"
        "  for (int i = 0; i < k; i++) { w(i + 1); }\n}\n"
    )
    got = behaves(tmp_path, src)
    assert own(got).count("int i") == 1


def test_a_macro_spelling_a_whole_statement_is_printed_expanded(tmp_path):
    """A statement is printed whole, its ``;`` with it: a macro spelling one is expanded."""
    path = tmp_path / "stmt.c"
    path.write_text(
        HEAD + "#define X return 0\nint f(void) {\n"
        "  if (p) { if (q) { w(1); } else { w(2); } } else { w(3); }\n"
        "  if (k) { X; }\n  w(4);\n  X;\n}\n"
    )
    got = r.reduce_unit(front.load(path))
    body = got[got.index("int f(void)") :]
    assert "X" not in body and body.count("return 0;") == 2


def test_a_definition_is_retyped_only_where_its_parameters_are_not_its_types(tmp_path):
    """An old-style definition's parameter its type promotes marks it retyped; a variadic
    or prototyped definition is not."""
    path = tmp_path / "retyped.c"
    path.write_text(
        "int v(int n, ...) { return n; }\nint a(int x[3], void g(void)) { return x[0]; }\n"
        "int c(c) char c; { return c; }\n"
    )
    unit = front.load(path, args=["-std=gnu89"])
    assert [f.decl.name for f in unit.functions if id(f) in unit.retyped] == ["c"]


def test_an_initializer_leaving_elements_out_keeps_its_designators(tmp_path):
    """Clang lists an initializer's elements in place, those left out implicit: each after
    such a gap is printed designated, and a union's by the member it sets; a structure
    whose members are unknown keeps its initializer as written."""
    src = (
        "union u { int a; long b; };\nstruct s { int x, y; };\n"
        "typedef struct { int x, y; } A;\n"
        "void f(void) { union u v = (union u){.b = k + 7}; struct s t = (struct s){.y = k};\n"
        "  int *m = (int[4]){[2] = 1, k}; A a = (A){.y = k + 1};\n"
        "  if (p) { if (q) { w(t.x); } else { w(t.y); } } else { w(m[2] + m[3]); }\n"
        "  w((int)v.b); w(m[0]); w(a.x); w(a.y);\n}\n"
    )
    got = behaves(tmp_path, src)
    assert "[2] = 1" in got and ".b = " in got and ".y = k" in got and ".y = k + 1" in got


def test_a_piece_calling_the_function_cut_has_its_declaration_first(tmp_path):
    """A piece defined before the function it was cut from, calling it, needs the function
    declared: an implicit declaration would not be its type."""
    path = tmp_path / "pieces.c"
    path.write_text(
        "long *f(long *v);\nstatic long *f_x1(long *v) { return f(v + 1); }\n"
        "static long *f_x2(long *v) { return v; }\n"
        "long *f(long *v) { return *v ? f_x1(v) : f_x2(v); }\n"
    )
    pieces = front.load(path).functions
    assert [d.name for d in r.prototypes(pieces)] == ["f_x1", "f_x2", "f"]
    assert [d.name for d in r.prototypes(pieces[1:])] == ["f_x2"]


def test_a_function_declared_by_a_function_typedef_keeps_its_return_type(tmp_path):
    """Clang spells a definition's type by the typedef an earlier declaration used: the
    definition is printed returning what the typedef's function does."""
    src = (
        "typedef void fn();\nfn f;\n"
        "void f() { if (p) { if (q) { x(); } else { y(); } } else { z(); } w(k); }\n"
    )
    got = behaves(tmp_path, src)
    assert "void f() {" in got


def test_bytes_that_are_not_utf8_are_kept_and_their_definition_left(tmp_path):
    """A file's bytes that are not UTF-8 come back as they were written; a definition
    holding some is left as written, another reduced."""
    arms = "if (p) { if (q) { x(); } else { y(); } } else { z(); }"
    raw = (
        HEAD.encode()
        + b"/* \xb6 */\n"
        + f"void f(void) {{ {arms} }}\n".encode()
        + f'void h2(void) {{ {arms} w(*"\xab"); }}\n'.encode("latin-1")
    )
    path = tmp_path / "bytes.c"
    path.write_bytes(raw)
    got = r.reduce_unit(front.load(path)).encode(errors=r.BYTES)
    assert b"/* \xb6 */\nvoid f(void) {\n" in got and got.endswith(raw[raw.index(b"void h2") :])


def test_a_switch_with_a_statement_before_its_first_label_is_left_as_written(tmp_path):
    """A ``switch`` whose body has a statement under no label is not in the arms form: its
    function stays as written, its calls still read through the body as a whole."""
    fn = (
        "void f(void) {\n  switch (k) {\n  ;\n  case 1: w(g());\n    w(1);\n"
        "  case 2: w(g());\n  }\n}\n"
    )
    path = tmp_path / "sw.c"
    path.write_text(HEAD + fn)
    assert fn in r.reduce_unit(front.load(path))


def test_each_goto_replaced_by_a_call_gets_a_call_of_its_own(cc):
    """A pass that edits a call's arguments in place edits each call once."""
    body, (call,) = cc.items("if (p) goto L1; x(); goto L1; L1:;"), cc.items("w(p);")
    done = c_ast.Compound(r.calling(body, {"L1": call}))
    got = [c for c in q.calls(done) if q.callee(c) == "w"]
    assert len(got) == 2 and not set(q.walk(got[0])) & set(q.walk(got[1]))
