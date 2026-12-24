"""Required branch edges on cursor paths, including loop and switch joins."""

from wayward_eagle.census import Unit
from wayward_eagle.cursors import CursorIndex, source_text
from wayward_eagle.streamguards import Guards


def scan(tmp_path, body):
    """Map uniquely spelled statements in a function to their CFG vertices."""
    path = tmp_path / "guards.c"
    path.write_text(
        "static int pos;\nvoid play(int op, int run) {\n" + body + "\n}\n", encoding="utf-8"
    )
    unit = Unit(path)
    index = CursorIndex(unit.flow(unit.functions[0]))
    cfg = index.graph.cfg
    vertices = {source_text(unit.c, n): i for i, n in enumerate(cfg.nodes) if n is not None}
    return Guards(index), vertices, cfg


def test_join(tmp_path):
    """A definition can survive only on the branch skipping a replacement."""
    guards, v, cfg = scan(
        tmp_path,
        """if (!run) return;
int next = pos + 1;
if (op) next = 0;
pos = next;""",
    )
    start, stop, other = v["int next = pos + 1"], v["pos = next"], v["next = 0"]
    assert guards.to(stop) == [{"function": "play", "line": 3, "test": "!run", "arm": "false"}]
    assert guards.between(cfg.entry, stop, set()) == guards.to(stop)
    assert guards.between(start, stop, set()) == []
    assert guards.between(start, stop, {start, stop, other}) == [
        {"function": "play", "line": 5, "test": "op", "arm": "false"}
    ]
    assert guards.between(start, stop, {v["op"]}) == []
    assert guards.between(v["op"], other, set()) == guards.to(other)[1:]
    assert guards.between(start, v["op"], set()) == []


def test_loop(tmp_path):
    """An early continue can only delay reaching the update inside the loop."""
    guards, v, _ = scan(
        tmp_path,
        """while (run) {
    if (op) { op--; continue; }
    pos++;
}
pos = 1;""",
    )
    assert [(g["test"], g["arm"]) for g in guards.to(v["pos++"])] == [
        ("run", "true"),
        ("op", "false"),
    ]
    assert [(g["test"], g["arm"]) for g in guards.to(v["pos = 1"])] == [("run", "false")]
    assert guards.to(v["run"]) == []


def test_switch(tmp_path):
    """Fallthrough and a shared break remove the specific case requirement."""
    guards, v, _ = scan(
        tmp_path,
        """switch(op) {
    case 0xFF: pos = 4;
    case 2: pos = 6; break;
    default: pos = 0;
}
switch(run) { case 5: return; }
pos++;""",
    )
    assert [g["arm"] for g in guards.to(v["pos = 4"])] == ["case 0xFF"]
    assert guards.to(v["pos = 6"]) == []
    assert [g["arm"] for g in guards.to(v["pos = 0"])] == ["default"]
    assert guards.to(v["pos++"]) == [
        {"function": "play", "line": 8, "test": "run", "arm": "default"}
    ]


def test_gotos(tmp_path):
    """Multiple entries and parallel edges do not imply a single guard."""
    guards, v, _ = scan(
        tmp_path,
        """if(op) goto load;
if (run) goto load;
load: pos++;
if(op==3) {} else {}
pos = 0;""",
    )
    assert guards.to(v["pos++"]) == []
    assert guards.to(v["pos = 0"]) == []
