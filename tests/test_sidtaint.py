"""Register-specific backward flow across calls, joins and play invocations."""

import json
import pytest

from wayward_eagle import cli
from wayward_eagle.census import Unit
from wayward_eagle.sidtaint import analyze, describe


@pytest.fixture(name="player")
def make_player(tmp_path):
    """Create a minimal player with mutable state and a hardware writer."""

    def build(body):
        path = tmp_path / "player.c"
        path.write_text(
            """typedef unsigned char byte;
void io_write(unsigned short, byte);
static byte position, count, scratch, unused, table[16];
""" + body,
            encoding="utf8",
        )
        return path

    return build


def by_statement(path):
    """Read the exact source vertex for each distinct statement."""
    return {s["statement"]: s for s in analyze(Unit(path))["sites"]}


def test_cross_frame(player):
    """A late store feeds the next play and overwrites earlier dead versions."""
    sites = by_statement(player("""void cgen_play(void){
    io_write(0xd402,position);
    position=2;
    position=count+1;
    count=3;
    unused++;
}"""))
    assert sites["position=2"]["value"] == 0
    assert sites["position=count+1"]["value"] == 4
    assert sites["count=3"]["value"] == 4
    assert not sites["unused++"]["value"]


def test_branches(player):
    """A counter guards pitch only, while an index addresses both writes."""
    sites = by_statement(player("""void cgen_play(byte lane){
    byte offset=7*lane;
    byte i=position;
    if(count){
        table[0]=2;
    }else{
        table[0]=4;
    }
    io_write(0xd400+offset,table[i]);
    io_write(0xd402+offset,table[1]);
    count--;
    position++;
}"""))
    freq = 1 | 128 | 16384
    assert sites["table[0]=2"]["value"] == freq
    assert sites["count--"]["guard"] == sites["count"]["control"] == freq
    assert sites["position++"]["address"] == freq
    assert sites["byte offset=7*lane"]["address"] == freq * 5
    assert sites["count--"]["value"] == 0


def test_contexts(player):
    """Calls sharing a helper retain their respective arguments and results."""
    sites = by_statement(player("""byte mix(byte input,byte ignored){
    return input+1;
}
void cgen_play(void){
    byte a=1;
    byte b=2;
    byte dead=3;
    scratch=mix(a,dead);
    io_write(0xd401,scratch);
    io_write(0xd418,mix(b,dead));
}"""))
    assert sites["byte a=1"]["value"] == 2
    assert sites["byte b=2"]["value"] == 1 << 24
    assert sites["byte dead=3"]["value"] == 0
    assert sites["return input+1"]["value"] == 2 | (1 << 24)


def test_helper_state(player):
    """Track scratch registers through a helper before their next overwrite."""
    sites = by_statement(player("""static void add(void){scratch+=1;}
void cgen_play(void){
    scratch=position;
    add();
    io_write(0xd400,scratch);
    scratch=count;
    add();
    io_write(0xd402,scratch);
}"""))
    assert sites["scratch=position"]["value"] == 1
    assert sites["scratch=count"]["value"] == 4
    assert sites["scratch+=1"]["value"] == 5


def test_ternary(player):
    """Classify conditional selection separately from external call arguments."""
    sites = by_statement(player("""byte external(byte);
void cgen_play(byte *ptr){
    byte *p=ptr;
    byte a=position;
    io_write(0xd415,count?external(a):*p);
    count=1;
}"""))
    assert sites["byte a=position"]["value"] == 1 << 21
    assert sites["byte *p=ptr"]["address"] == 1 << 21
    assert sites["count=1"]["guard"] == 1 << 21


def test_cli(player, capsys):
    """Keep unresolved addresses visible even when they are excluded as seeds."""
    path = player("""void play(byte i){
    io_write(0xd400+i,position);
    io_write(0xd41c,position);
}""")
    args = ["sid-taint", "--entry", "play", str(path)]
    cli.main(args + ["--exclude-unresolved"])
    report = json.loads(capsys.readouterr().out)
    assert report["sinks"] == {"unresolved": 1, "unrecognized": 1}
    assert report["counts"]["unattributed"] == 2
    cli.main(args)
    assert json.loads(capsys.readouterr().out)["counts"]["value"] == 1
    with pytest.raises(ValueError, match="entry"):
        analyze(Unit(path))


def test_annotation(player, capsysbinary):
    """Annotations retain physical line numbers and reveal shared outputs."""
    path = player("""void cgen_play(void){
    byte value=position;
    io_write(0xd40b,value);
    io_write(0xd417,value);
    unused=3;
}""")
    cli.main(["sid-taint", "--format", "c", str(path)])
    text = capsysbinary.readouterr().out
    assert b"SID value=v1.ctrl res.filt" in text
    assert b"unused=3;\n" in text
    assert text.count(b"\n") == path.read_bytes().count(b"\n")
    assert describe((1 << 25) - 1) == "all"


def test_recursive(player):
    """Recursive calls have a finite set of sites."""
    sites = by_statement(player("""void emit(byte n){
    if(n)emit(n-1);
    else io_write(0xd400,position);
}
void cgen_play(void){emit(count); position++;}"""))
    assert sites["position++"]["value"] == 1
