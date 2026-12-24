"""State evidence across repeated play calls and split translation units."""

import json
import re

import pytest

from wayward_eagle import cli
from wayward_eagle.census import Unit
from wayward_eagle.sidstate import recover

HEAD = """typedef unsigned char byte;
void io_write(unsigned short,byte);
"""


def scan(folder, body, **kwargs):
    """Expose the evidence by name for fixtures without shadowing."""
    path = folder / "player.c"
    path.write_text(HEAD + body, encoding="utf8")
    text, report = recover(Unit(path), **kwargs)
    return text, {r["original"]: r for r in report["symbols"]}, report


def test_scheduler(tmp_path):
    """Separate an actual reload from a decrement on the opposite guard arm."""
    _, rows, report = scan(
        tmp_path,
        """
byte beat,polarity,osc,ticks;
void cgen_play(void){
 byte v1=beat;
 beat=v1-1;
 if(v1==1){beat=6;io_write(0xd400,osc);}
 if(polarity==0){osc++;polarity=1;}
 else{osc--;polarity=polarity-1;}
 ticks++;
 if(ticks&1)io_write(0xd401,osc);
}
""",
    )
    assert rows["beat"]["state_role"] == "countdown"
    assert rows["beat"]["reload_values"] == ["6"]
    assert rows["beat"]["reloads"] == [("cgen_play", 8)]
    assert rows["polarity"]["reloads"] == []
    assert rows["polarity"]["state_role"] != "countdown"
    assert rows["ticks"]["state_role"] == "tick_counter"
    assert rows["v1"]["snapshot_of"] == "beat"
    assert "frequency" in report["groups"]


def test_cursor(tmp_path):
    """A read-only table and a storage-backed index play distinct roles."""
    data, rows, report = scan(
        tmp_path,
        """
static byte pos, ram[32];
#define data ((byte *)(ram+4))
void cgen_play(void){
 byte v2=pos;
 pos=v2+1;
 io_write(0xd405,data[v2]);
}
""",
    )
    assert rows["pos"]["state_role"] == "cursor"
    assert rows["pos"]["index_uses"] == [("cgen_play", 9)]
    assert rows["data"]["scope"] == "view"
    assert rows["data"]["readers"] == [("cgen_play", 9)]
    assert report["groups"]["streams"] == ["pos"]
    assert b"cursor" in data


def test_accumulator(tmp_path):
    """Recover an inter-byte comparison, its independently maintained state and guards."""
    _, rows, report = scan(
        tmp_path,
        """
byte lo,hi,rate,dir;
void cgen_play(void){
 byte v1=lo;
 byte v2=v1+rate;
 lo=v2;
 if(dir){hi=hi+(v2<v1);}
 else{hi=hi-1;}
 io_write(0xd416,hi);
}
""",
    )
    assert rows["lo"]["state_role"] == "accumulator"
    assert rows["rate"]["operand_for"] == ["lo"]
    assert rows["dir"]["controls"] == ["hi"]
    assert rows["hi"]["state_role"] == "buffer"
    assert [(p["source"], p["target"]) for p in report["couplings"]] == [("lo", "hi")]


def test_copies(tmp_path):
    """Reassigned and incremented locals have no single saved source."""
    _, rows, _ = scan(
        tmp_path,
        """
byte a,b,t[4];
void cgen_play(void){
 byte v1=a;
 if(b){v1=b;}
 byte v2=a;
 v2++;
 io_write(0xd400,v1);
 io_write(0xd401,v2);
 io_write(0xd402,t[0]);
 io_write(0xd403,t[1]);
}
""",
    )
    assert all("snapshot_of" not in rows[v] for v in ("v1", "v2"))
    assert rows["t"]["state_role"] == "table"


def test_functions(tmp_path):
    """Group a seven-register writer and a state updater under distinct names."""
    sinks = "".join(f"io_write({0xd400+i},x);" for i in range(7))
    data, rows, _ = scan(
        tmp_path,
        """
byte x,y;
static void f1(void){"""
        + sinks
        + """}
static void f2(void){io_write(0xd416,y);}
static void f3(void){y++;}
void cgen_play(void){f1();f2();f3();}
""",
    )
    assert rows["f1"]["suggested"] == "write_voice"
    assert b"write_cutoff_high();" in data and b"update_cutoff();" in data
    assert rows["x"]["field"] is None


def test_unresolved(tmp_path):
    """Exclude unresolved destinations from direct evidence as well as transitive masks."""
    src = "byte x; void cgen_play(byte i){io_write(0xd400+i,x);}"
    assert scan(tmp_path, src)[1]["x"]["tentative"]
    assert not scan(tmp_path, src, trusted=True)[1]["x"]["suggested"]
    with pytest.raises(ValueError, match="not found"):
        scan(tmp_path, src, entry="missing")


def test_split(tmp_path, capsysbinary):
    """A sibling's stride initializer resolves a previously ambiguous voice offset."""
    play = tmp_path / "play.c"
    state = tmp_path / "state.c"
    play.write_text(
        HEAD + """extern const byte offsets[];
byte x;
void play(byte i){io_write(0xd402+offsets[i],x);}
""",
        encoding="utf8",
    )
    state.write_text("const byte offsets[]={0,7,14};", encoding="utf8")
    args = ["sid-state", str(play), "--state", str(state), "--entry", "play"]
    assert cli.main(args) == 0
    report = json.loads(capsysbinary.readouterr().out)
    assert not next(s for s in report["symbols"] if s["original"] == "x")["tentative"]
    assert cli.main([*args, "--format", "preview"]) == 0
    text = capsysbinary.readouterr().out
    assert b"pulse_low_register_input" in text and b"{0,7,14}" not in text


def test_scheduler_chain(tmp_path):
    """A periodic reload controls the per-voice countdown."""
    _, rows, _ = scan(
        tmp_path,
        """
byte beat,seq;
void cgen_play(void){
    beat=beat-1;
    if(!beat) {beat=7;}
    if(beat==7){
      seq=seq-1;
      if(!seq){io_write(0xd404,1); seq=4;}
    }
}
""",
    )
    assert "seq" in rows["beat"]["controls"]
    assert "scheduler_" in rows["beat"]["suggested"]
    assert rows["seq"]["state_role"] == "countdown"


def test_annotations(tmp_path, capsysbinary):
    """A split player keeps its exact spelling and line numbers outside added comments."""
    play = tmp_path / "play.c"
    state = tmp_path / "state.c"
    source = HEAD + "extern byte x;\nvoid cgen_play(void){\n byte v2=x;\n io_write(0xd400,v2);\n}"
    play.write_text(source, encoding="utf8")
    state.write_text("byte x=2;", encoding="utf8")
    cli.main(["sid-state", str(play), "--state", str(state), "--format", "c"])
    annotated = capsysbinary.readouterr().out.decode()
    assert "x = frequency_low_register_input" in annotated
    assert re.sub(r" /\* SID .*? \*/", "", annotated) == source
