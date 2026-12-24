"""SID register sinks with explicit evidence for lane selection."""

from wayward_eagle.census import Unit
from wayward_eagle.cursors import CursorIndex
from wayward_eagle.sidsinks import register_mask, resolve


def sinks(tmp_path, writes, reader=resolve):
    """Analyse a toy player with a permuted voice table and a non-lane table."""
    path = tmp_path / "voice.c"
    path.write_text(
        """typedef unsigned char byte;
void io_write(unsigned short, byte);
void other(unsigned short, byte);
static const byte fixed[]={ 7, 14, 0 };
byte bytes[]={ 99, 14, 0, 7, 9 };
#define voices ((const byte *)(bytes+1))
#define PW_LO(n) (0xd402 + 7*(n))
void play(byte i) {
""" + writes + "\n}\n",
        encoding="utf8",
    )
    unit = Unit(path)
    index = CursorIndex(unit.flow(unit.functions[0]))
    return [
        row
        for v in index.graph.cfg.order
        if (stmt := index.graph.cfg.nodes[v]) is not None and (row := reader(index, v, stmt))
    ]


def test_registers(tmp_path):
    """Reject nonpitch and nonpulse addresses or calls through unrelated names."""
    rows = sinks(
        tmp_path,
        """
    io_write(0xd400,i);
    io_write(0xd408,i);
    io_write(PW_LO(2),i);
    io_write(0xd403,i);
    io_write(0xd404,i);
    io_write(0xd415,i);
    io_write(i,i);
    io_write(i+0xd404,i);
    other(0xd400,i);""",
    )
    assert {(r["output"], r["byte"], tuple(r["voices"])) for r in rows} == {
        ("frequency", "lo", (0,)),
        ("frequency", "hi", (1,)),
        ("pwm", "lo", (2,)),
        ("pwm", "hi", (0,)),
    }
    assert all(r["evidence"] == "constant" for r in rows)


def test_permutation(tmp_path):
    """The reaching definition and displaced byte initializer fix the initial mapping."""
    (row,) = sinks(tmp_path, "byte offset=voices[i]; io_write(PW_LO(0)+offset,i);")
    assert row == {
        "output": "pwm",
        "byte": "lo",
        "lane": "i",
        "storage": "bytes",
        "displacement": 1,
        "offsets": [14, 0, 7],
        "voices": [2, 0, 1],
        "evidence": "initializer",
        "offset": "voices[i]",
    }


def test_dynamic(tmp_path):
    """A stride or an arbitrary byte read alone cannot prove the lanes reached."""
    rows = sinks(
        tmp_path,
        """
    io_write(PW_LO(i),0);
    io_write(bytes[i]+0xd400,0);
    io_write(0xd401+i,0);""",
    )
    assert {(r["output"], r["byte"], r["lane"]) for r in rows} == {
        ("frequency", "lo", "i"),
        ("frequency", "hi", ""),
        ("pwm", "lo", "i"),
    }
    assert all(r["voices"] == [] and r["evidence"] == "unresolved" for r in rows)


def test_register_mask(tmp_path):
    """Every writable address has exactly one bit, excluding readable ports."""
    writes = "".join(f"io_write({a},i);\n" for a in range(0xD3FF, 0xD41D))
    rows = sinks(tmp_path, writes, register_mask)
    assert {mask for mask, evidence in rows if evidence == "constant"} == {
        1 << i for i in range(25)
    }
    assert rows.count((0, "unrecognized")) == 5


def test_voice_evidence(tmp_path):
    """Distinguish immutable mappings, initializer hints and unproved offsets."""
    rows = sinks(
        tmp_path,
        """
    io_write(0xd404+fixed[1],i);
    io_write(0xd405+voices[0],i);
    io_write(0xd406+voices[i],i);
    io_write(i*7+0xd402,i);
    io_write(0xd403+i,i);
    io_write(0xd415+i,i);
    other(0xd400,i);""",
        register_mask,
    )
    assert set(rows) == {
        (1 << 18, "initializer"),
        ((1 << 5) | (1 << 12) | (1 << 19), "initializer"),
        ((1 << 6) | (1 << 13) | (1 << 20), "initializer"),
        ((1 << 2) | (1 << 9) | (1 << 16), "stride"),
        ((1 << 3) | (1 << 10) | (1 << 17), "unresolved"),
        (0, "unrecognized"),
    }
