"""Evidence of feedback visible across successive play calls."""

import json

import pytest
from wayward_eagle import cli
from wayward_eagle.census import Unit
from wayward_eagle.recurrences import analyze

PRELUDE = """typedef unsigned char byte;
void io_write(unsigned short,byte);
static byte a,b,x,y,up,down,gate,stride,direction;
static byte pos[3],limit[3];
"""
SWEEP = """void play(void){
    if(!gate) return;
    if(up){
        up--;
        a+=stride;
    }else if(down){
        down=down-1;
        a-=stride;
    }else{
        up=2;
        down=4;
    }
    io_write(0xd402,a);
    if(direction) b=b+2;
    else b=b-2;
    io_write(0xd400,b);
}"""


@pytest.fixture(name="source")
def fixture_source(tmp_path):
    """Produce a small independent translation unit."""

    def build(body):
        path = tmp_path / "feedback.c"
        path.write_text(PRELUDE + body, encoding="utf8")
        return path

    return build


def test_two_groups(source, capsys):
    """A shared gate controls distinct accumulators and only one has counters."""
    path = source(SWEEP)
    cli.main(["sid-recurrences", "--entry", "play", str(path)])
    report = json.loads(capsys.readouterr().out)
    groups = {g["mask"]: g for g in report["groups"]}
    assert set(groups) == {1, 4}
    assert groups[1]["fields"] == ["b"] and not groups[1]["counters"]
    assert {c["fields"][0] for c in groups[4]["counters"]} == {"up", "down"}
    assert {s["statement"] for c in groups[4]["counters"] for s in c["reloads"]} == {
        "up=2",
        "down=4",
    }
    assert {s["statement"] for c in groups[4]["counters"] for s in c["reload_tests"]} == {
        "up",
        "down",
    }
    assert any(t["statement"] == "!gate" and t["groups"] == [0, 1] for t in report["shared_tests"])


def test_annotation(source, capsysbinary):
    """Machine comments retain source line references."""
    path = source(SWEEP)
    cli.main(["sid-recurrences", "--entry", "play", "--format", "c", str(path)])
    data = capsysbinary.readouterr().out
    assert b"feedback +" in data and b"shared G0,G1" in data
    assert data.count(b"\n") == path.read_bytes().count(b"\n")


def test_scratch(source):
    """Shared arithmetic has separate call contexts and scratch is overwritten."""
    path = source("""void plus(void){ x=x+y; }
void minus(void){ x=x-y; }
void play(byte i){
    x=pos[i]; y=limit[i];
    if(direction) plus(); else minus();
    pos[i]=x;
    io_write(0xd402+7*i,pos[i]);
}""")
    groups = analyze(Unit(path), "play", trusted=True)["groups"]
    assert len(groups) == 1
    group = groups[0]
    assert group["fields"] == ["pos[i]"]
    assert group["operands"] == ["limit[i]"]
    assert {s["statement"] for s in group["calls"]} == {"plus()", "minus()"}


def test_reload_after_output(source):
    """The post-write counter selects the next step for a later invocation."""
    path = source("""void play(byte i){
    if(direction) a=a+stride; else a=a-stride;
    io_write(0xd402,a);
    if(gate) { up=7; return; }
    byte left=up;
    up=left-1;
    if(left==1){ up=3; stride=limit[i]; }
}""")
    groups = analyze(Unit(path), "play")["groups"]
    assert len(groups) == 1
    group = groups[0]
    (count,) = group["counters"]
    assert [r["statement"] for r in count["reloads"]] == ["up=3"]
    assert [r["statement"] for r in count["other_writes"]] == ["up=7"]


@pytest.mark.parametrize(
    "body",
    [
        "a=0; if(gate)a++;else a--; io_write(0xd400,a);",
        "if(gate)a++;else a--; io_write(0xd400,b);",
        "if(gate)pos[i]=pos[j]+1;else pos[i]=pos[j]-1; io_write(0xd400,pos[i]);",
        "a++;a--;io_write(0xd400,a);",
        "if(gate)a++;else a=0;io_write(0xd400,a);",
    ],
)
def test_no_paired_feedback(source, body):
    """Reject dead, one-sided, unrelated-lane and overwritten candidates."""
    path = source("void play(byte i, byte j){" + body + "}")
    assert not analyze(Unit(path), "play")["groups"]


def test_filter(source):
    """Unknown offsets seed only the unfiltered analysis."""
    path = source("void play(byte i){if(gate)a++; else a--; io_write(0xd400+i,a);}")
    unit = Unit(path)
    assert analyze(unit, "play")["groups"]
    assert not analyze(unit, "play", trusted=True)["groups"]
    with pytest.raises(ValueError, match="entry"):
        analyze(unit)


@pytest.mark.parametrize(
    "body",
    [
        "pos[i]=7; if(gate)pos[i]++;else pos[i]--;",
        "if(gate)pos[i]++;else pos[j]--;",
    ],
)
def test_array_identity(source, body):
    """A common backing array cannot establish feedback on its own."""
    path = source(
        "void play(byte i,byte j){" + body + "io_write(0xd400,pos[i]);io_write(0xd401,pos[j]);}"
    )
    assert not analyze(Unit(path), "play")["groups"]


def test_forwarded_lane(source):
    """A typed lane forwarded under another name connects complementary updates."""
    path = source("""void fall(byte j){pos[j/7]--;}
void play(byte i){
    if(gate)pos[i/7]++;
    else fall(i);
    io_write(0xd400,pos[i/7]);
}""")
    groups = analyze(Unit(path), "play")["groups"]
    assert len(groups) == 1 and set(groups[0]["fields"]) == {"pos[j/7]", "pos[i/7]"}
    path.write_text(
        path.read_text(encoding="utf8").replace("fall(i)", "fall(i+1)"), encoding="utf8"
    )
    assert not analyze(Unit(path), "play")["groups"]


def test_carry_link(source):
    """A low-byte comparison controls high-byte feedback under the same selector."""
    path = source("""void play(void){
    byte old=a;
    if(direction){
        a=old+stride;
        if(a<old) b++;
        x++;
    }else{
        a=old-stride;
        if(old<stride) b--;
        x--;
    }
    io_write(0xd402,a);
    io_write(0xd403,b);
    io_write(0xd400,x);
}""")
    groups = analyze(Unit(path), "play")["groups"]
    assert {tuple(group["fields"]) for group in groups} == {("a", "b"), ("x",)}
