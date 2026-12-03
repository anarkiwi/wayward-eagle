# Structured gotos (experimental, not released)

`wayward_eagle.c.structure` removes forward gotos before the reduction runs, so that
the rewrites after it see goto-free regions. It lives on the `structurer` branch and is
not part of a release. This page records what it does, what it costs under the census, and
why it was not shipped, for when the census or the lifter's output changes.

## Method

For each label whose gotos all lie before it in its own statement list (92 of the 99
gotos in the captured lifter inputs; backward gotos and gotos into a block stay), the first
that removes the label:

1. the skipped statements sunk onto the one path falling to the label (`sink.sunk`);
2. those statements guarded by the negated conditions of the gotos' paths
   (`joins.rejoined`);
3. the statements after the one statement holding every goto made a function returning
   nothing (or one variable), its call sunk onto each path falling to the label
   (outlined rest);
4. a flag, by outward movement (Erosa and Hendren, *Taming control flow*, 1994): a goto
   sets `skip_LABEL` and breaks out of each loop or `switch` holding it; the rest of a list
   runs under `if (!skip_LABEL)`. Where only one arm of an `if` can fall through, the rest
   moves into that arm instead, recursively, with no flag and no copy.

Extraction also cuts by size (`reduce.SIZE`, 60 statements), since label cuts no longer
split long functions.

## Which joins need memory

At an unstructured join the code after it depends on the path that reached it. That fact
lives in one of: the program counter (a goto), duplicated code, a variable (a flag or a
re-evaluated condition), or a function boundary (a call). No optimisation removes a flag
that carries real path information: jump threading, the pass that would, puts the goto or
the copy back.

On the readability set (the five tunes and 45 fuzz players, 93 reducer calls), of 32 labels
reaching step 3:

| outcome | labels |
|---|---|
| outlined (a function called on each path) | 7 |
| extraction refused: the rest leaves two or more variables live, or leaves early | 12 |
| several statements hold the gotos | 5 |
| no statements between the gotos and the label | 4 |
| the sink kept the label | 4 |

The 12 refused extractions are the joins that need memory: C returns one value, so a rest
that sets two live variables cannot be a call without a structure or pointers, and gets a
flag.

## What the census charges

| form | census classes it raises |
|---|---|
| goto | `goto`, cognitive +1 |
| duplicated code | `duplicate-code`, size |
| flag | `edge-copy` (a flag is one value merged by copies on each edge), locals, cognitive (the guards), `duplicate-code` (repeated `skip = 1; break;` pairs, two statements where one `goto` was) |
| re-evaluated condition | cognitive (longer conditions), locals (snapshots of operands) |
| call | a function, opaque names, parameters (a flag passed to a helper is a `copy-variable`) |

Readability set, without and with the structurer (size cut included):

| measure | without | with |
|---|---|---|
| goto | 6 | 0 |
| functions cut at a label | 26 | 0 |
| extractions refused because a goto crosses the block | 418 | 10 |
| cognitive complexity | 117 | 121 |
| largest function's statements, summed | 1345 | 1426 |
| locals | 915 | 986 |
| `duplicate-code` | 4 | 9 |
| `edge-copy` | 11 | 30 |

Every compile-and-run behaviour test passes with it. Four tests asserting the label-cut
shapes it replaces (`f_L2` tail pieces, a parameter kept across a label) fail, as expected.

## Corpus

The 100-tune corpus at gravity-inversion 12cff0f, against the same reducer without the
structurer (wayward-eagle `switch-sink`), liftcheck and `tools/divergence.py` over every
call; measures over the 67 tunes both sides lift:

| measure | without | with | change |
|---|---|---|---|
| goto | 273 | 56 | -79% |
| cognitive | 9011 | 8638 | -4.1% |
| size (largest function's statements) | 8112 | 6040 | -25.5% |
| cognitive + size | 17123 | 14678 | -14.3% |
| locals | 4684 | 4796 | +2.4% |
| `duplicate-code` | 41 | 61 | +20 |
| `edge-copy` | 39 | 134 | +95 |
| `copy-variable` | 23 | 29 | +6 |
| opaque names | 6235 | 6089 | -2.3% |
| PRG bytes | 412801 | 411923 | -0.2% (largest growth +1.5%, 082 and 092) |

Correctness, the criteria's veto:

- 043 first diverges at call 394 (SID writes and state) where without the structurer it
  first diverges at call 7105 (a trap): a behaviour the structurer changes;
- 071, 072, 073 fail `-Werror`: a store guarded by `if (!skip_LABEL)` reads a variable set
  only on the paths that leave the flag clear, which clang cannot correlate
  (`-Wsometimes-uninitialized`); correct at run time;
- 051 and 054 no longer finish their lift within liftcheck's 900 s (051 not within 1700 s
  either): the reduction does not end, or takes far longer, with the structurer.

The corpus disagrees with the readability set on the readability bounds: there the costs
dominated, on the corpus the size and cognitive gains do. Size gains come from extraction
seeing whole regions (and the size cut); `edge-copy` and `duplicate-code` are the flags.

## Decision

The criteria were fixed before measuring: no new divergence over all calls of every corpus
tune; `duplicate-code` not rising; cognitive plus size within +2%; locals within +5%; PRG
bytes reported past +5%. On the corpus it meets the cognitive + size, locals and PRG bounds
but fails `duplicate-code` and correctness (043's earlier divergence, three `-Werror`
failures, two lifts past the timeout), so it is not shipped and the label passes it would
replace stay. A structurer that ships needs: 043's divergence found and fixed; flags the
compiler can follow (or none at the guarded reads); and no flag-and-jump pairs repeated
across `switch` arms.

Tools: `tools/goto_barriers.py` counts the gotos in and out of captured reducer calls,
extractions refused because of a goto, and label cuts.
