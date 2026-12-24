"""Check the scope, meaning and safety of reverse-use names."""

from wayward_eagle.census import Unit
from wayward_eagle.sidnames import preview


def labels(path, body):
    """Summarize a self-contained player."""
    path.write_text(
        """typedef unsigned char byte;
void io_write(unsigned short, byte);
byte S_1;
""" + body,
        encoding="utf8",
    )
    data, rows = preview(Unit(path))
    return data.decode(), {row["original"]: row for row in rows}


def test_output_roles(tmp_path):
    """Low and high lanes merge across branches and voices."""
    data, rows = labels(
        tmp_path / "play.c",
        """
void f(byte v1){io_write(0xd400,v1);}
void cgen_play(void){
  byte v1=S_1;
  byte v2=v1+1;
  f(v1);
  io_write(0xd408,v1);
  io_write(0xd402,v2);
  io_write(0xd400,v2);
}""",
    )
    assert "f(byte frequency_low_input_v1)" in data
    assert "byte v1=S_1;" in data
    assert rows["S_1"]["role"] == "value" and not rows["S_1"]["suggested"]
    assert rows["v2"]["suggested"] is None


def test_global(tmp_path):
    """Index demand stays separate from the table contents."""
    data, rows = labels(
        tmp_path / "play.c",
        """
byte array0[16];
void cgen_play(void){
  byte v1=S_1;
  io_write(0xd403,array0[v1]);
}""",
    )
    assert "pulse_high_input_array0" in data
    assert rows["v1"]["role"] == "address"
    assert "pulse_high_address_S_1" in data


def test_reused(tmp_path):
    """Shared envelope inputs, shadowed spellings and collisions."""
    data, rows = labels(
        tmp_path / "play.c",
        """
byte frequency_low_input_v1;
void cgen_play(void){
 {byte v1=S_1;io_write(0xd400,v1);}
 {byte v1=S_1;io_write(0xd402,v1);}
 byte v3=S_1;
 io_write(0xd405,v3);
 io_write(0xd406,v3);
}""",
    )
    assert "byte v1=S_1" in data and "pulse_low_input_v1" in data
    assert rows["v3"]["field"] == "envelope"


def test_macro_view(tmp_path):
    """The view has its own identity, separate from the shared backing image."""
    data, rows = labels(
        tmp_path / "play.c",
        """
byte image[32];
#define R1 ((byte *)(image + 8))
void cgen_play(byte v3){
 byte v1=R1[1];
 io_write(0xd400+v3,v1);
}
""",
    )
    assert rows["R1"]["scope"] == "view"
    assert "possible_frequency_low_input_R1[1]" in data
    assert "#define R1 " in data
    assert rows["v1"]["tentative"]
