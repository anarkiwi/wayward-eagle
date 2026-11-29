"""Pieces named by a caller's callback."""

from conftest import HEAD, deep, strict
from wayward_eagle.c import prototypes, reduce_function, render
from wayward_eagle.c.query import walk

SRC = (
    "void f(void) { if (c0) { "
    + deep(5, "q = q + 1; x();")
    + " } else { "
    + deep(5, "k = k + 1; y();")
    + " } }"
)


def reduced(cc, name):
    """The functions of :data:`SRC` reduced with callback ``name``, and their C."""
    got = reduce_function(cc.unit(SRC).functions[-1], {"trap"}, name=name)
    return got, render(prototypes(got) + got)


def test_pieces_take_the_names_given(cc, tmp_path):
    """Each piece, its prototype and each call of it take the callback's name; the callback
    sees the function cut's name and the piece, statements of which carry their ``coord``."""
    seen = []

    def name(parent, piece):
        coords = [n.coord for n in walk(piece.body) if n.coord is not None]
        seen.append((parent, piece.decl.name, coords))
        return f"play_loop_{0x6374 + len(seen)}"

    got, text = reduced(cc, name)
    assert [f.decl.name for f in got] == ["play_loop_25461", "f"]
    assert seen[0][:2] == ("f", "f_x1") and seen[0][2]
    assert "static void play_loop_25461(void);" in text
    assert "play_loop_25461();" in text and "f_x1" not in text
    assert strict(tmp_path / "t.c", HEAD + text) == ""


def test_names_that_are_kept(cc):
    """None, the same name, a non-identifier, or a name already taken keeps WE's name."""
    for want in (None, "f_x1", "9lives", "f", "q x"):
        got, _ = reduced(cc, lambda _p, _f, w=want: w)
        assert [f.decl.name for f in got] == ["f_x1", "f"], want


def test_two_pieces_asking_one_name(cc):
    """The second piece asking for a name the first took keeps its own."""
    src = SRC.replace("x();", "x(); if (c6) { if (c5) { if (c4) { if (c3) { w(1); } } } }")
    got = reduce_function(cc.unit(src).functions[-1], {"trap"}, name=lambda _p, _f: "same")
    names = [f.decl.name for f in got]
    assert names.count("same") == 1 and len(set(names)) == len(names)
