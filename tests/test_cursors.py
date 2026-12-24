"""Persistent cursor hypotheses from typed C graphs."""

import json

import pytest

from wayward_eagle import cli
from wayward_eagle.census import Unit
from wayward_eagle.cursors import report

HEADER = """
typedef unsigned char byte;
static byte position, slots[32];
static const byte data[256];
#define phase ((byte *)(slots + 8))
#define other ((byte *)(slots + 16))
void consume(byte);
"""


def sample(tmp_path, body):
    """Parse one repeated function with an arbitrary lane parameter."""
    path = tmp_path / "tick.c"
    path.write_text(HEADER + "void tick(byte channel){\n" + body + "\n}\n")
    unit = Unit(path)
    return list(report(unit.flow(unit.functions[0])))


def test_sentinel(tmp_path):
    """Re-enter through the load on the equality arm of a break condition."""
    rows = sample(
        tmp_path,
        """byte i, event;
for (;;) {
  i=phase[channel];
  event=data[12+i];
  if(event!=255) break;
  phase[channel]=0;
}
phase[channel]=i+1;""",
    )
    (row,) = rows
    assert row["cell"] == "phase[channel]" and row["access"] == "data[12+i]"
    assert [row[key]["line"] for key in ("load", "lookup", "advance")] == [11, 12, 16]
    (retry,) = row["retries"]
    assert (retry["sentinel"], retry["restart"]) == (255, 0)
    assert retry["guard"]["line"] == 13 and retry["reset"]["line"] == 14


def test_reverse(tmp_path):
    """Recognize the swapped test, nonzero reset and backward stride."""
    (row,) = sample(tmp_path, "while(42==data[position]) position=31; position-=2;")
    assert row["stride"] == -2
    assert [(r["sentinel"], r["restart"]) for r in row["retries"]] == [(42, 31)]


@pytest.mark.parametrize(
    "body,step",
    [
        ("consume(data[position++]);", 1),
        ("static byte x; consume(data[x]); --x;", -1),
        ("consume(data[slots[2]]); slots[2]+=3;", 3),
        ("byte x=position; byte y=x; consume(data[y]); position=y-4;", -4),
        ("if(channel) return; consume(data[position]); position=position+2;", 2),
    ],
)
def test_index(tmp_path, body, step):
    """Identify scalar and indexed forms without requiring a sentinel."""
    (row,) = sample(tmp_path, body)
    assert row["stride"] == step and not row["retries"]


@pytest.mark.parametrize(
    "body",
    [
        "for(byte i=0;i<4;i++) consume(data[i]);",
        "position=0; consume(data[position]); position++;",
        "consume(data[position]); position++; position=0;",
        "consume(data[position]); position=3; position++;",
        "position++;",
        "byte i=position; if(channel)i=5; consume(data[i]); position=i+1;",
        "if(channel){consume(data[position]);return;}else position++;",
        "consume(data[phase[channel]]);other[channel]++;",
        "consume(data[phase[channel]]);phase[channel+1]++;",
        "consume(data[phase[channel]]);channel++;phase[channel]++;",
        "consume(data[position]);position+=channel;",
        "byte *ptr=slots;consume(data[ptr[channel]]);ptr[channel]++;",
        "volatile byte x=0;consume(data[x]);x++;",
        "consume(data[position]);return;position++;",
    ],
)
def test_reject(tmp_path, body):
    """Exclude scratch loops, unsupported locations and disconnected evidence."""
    assert not sample(tmp_path, body)


def test_reset_without_retry(tmp_path):
    """A reset returning directly does not retry in the same invocation."""
    (row,) = sample(tmp_path, "if(data[position]==0){position=1;return;}position++;")
    assert not row["retries"]


def test_cli(tmp_path, capsys):
    """Report a parsed access, its update and function to a JSON consumer."""
    (tmp_path / "sample.h").write_text(HEADER)
    path = tmp_path / "tick.c"
    path.write_text("#include <sample.h>\nvoid tick(void){ consume(data[position]); position++; }")
    assert cli.main(["cursors", "-I", str(tmp_path), str(path)]) == 0
    (row,) = json.loads(capsys.readouterr().out)[str(path)]
    assert (row["function"], row["cell"], row["stride"]) == ("tick", "position", 1)


def test_hold(tmp_path):
    """A second sentinel can suspend consumption until the next call."""
    (row,) = sample(
        tmp_path,
        """for(;;){
    byte tag=data[slots[channel]];
    if(tag==17){slots[channel]=2;continue;}
    if(tag!=31) slots[channel]++;
    break;
    }""",
    )
    assert [r["sentinel"] for r in row["retries"]] == [17]
    assert [h["sentinel"] for h in row["holds"]] == [31]
