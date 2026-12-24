# Reading SID dependencies

## Quick start

```sh
wayward-eagle sid-state play.c --state state.c -I include --format c > annotated.c
wayward-eagle sid-state play.c --state state.c -I include --format preview > reading.c
wayward-eagle sid-state play.c --state state.c -I include > state.json
```

Use `--format c` for a copy with alias comments on the first occurrence of
state fields, functions and saved values. This keeps the original identifiers
and line numbers. It skips existing comment delimiters and continuation lines.
Use `--format preview` to see the aliases in place. The JSON report supplies
the source evidence for the names.

For a single translation unit omit `--state`. Save the JSON on the original
source to preserve evidence for state that can move across function boundaries.
For a reduced, annotated copy, run `regions` on the original source and then
`sid-state --format c` on its output with the same headers. Inserting comments
first can prevent source-sensitive rewrites from matching. Keep each report
with the exact source it describes. The annotations alone do not reduce
control complexity.

## Register aliases

```python
from wayward_eagle.census import Unit
from wayward_eagle.sidnames import preview

display, evidence = preview(Unit("player.c", args=["-Ic64"]))
```

Use the returned bytes for display only. Keep the original source for
compilation. Aliases can refer to external variables, macro views and
parameters whose declarations live in other files. The evidence rows
identify each variable by scope, first visible line and original name.

The pass follows reads from the repeated play graph through calls, locals
and static memory. It records demand at each use, including reads of
constants with no observed writer. Each symbol accumulates a mask per
role across callers. Direct data takes priority over immediate conditions,
address dependencies and transitive control. A single field in the
highest-priority role earns a suggested name. Low and high register halves
can combine into a word family. Mixed unrelated families and names that
would collide with existing identifiers are left alone.

A resolved sink describes a register destination. It cannot distinguish
a frequency table from a transposition offset or a vibrato contribution.
A possible name relies on an unresolved indexed destination. Unrecognized
writes are outside this analysis. Aliasing and control dependencies may
overapproximate the set of consumers. No name proves a musical purpose.

## Persistent state

The default entry is `cgen_play`. Use `--entry` for other players.
The optional state file should contain the matching generated definitions
for a split player. It is appended to the analysis input after the play file.
Line numbers refer to that combined translation. The preview shows only the
play file. Use compatible headers with include guards and distinct internal
symbols in the two units. Use `--exclude-unresolved` to remove unknown
voice offsets from the register analysis. Structural observations such as
cursor steps remain available.

Python callers use `sidstate.recover(Unit(path))` for display bytes and
the report. Each symbol records its original spelling, suggested alias,
scope and first source line. Global symbols and macro views include readers,
writers, tests, lookup uses, arithmetic, increments and reloads as function
and line pairs with optional step or operator. The evidence concerns the
reachable play graph. It does not account for writes from initialization,
other interrupt handlers or external code.

A repeated cell used as a subscript and advanced by a constant supplies
cursor evidence. A countdown also requires a separate reload controlled
by a test of the same cell with a decrement on every path to that test.
A scheduler label requires control over another stepped cell. Arithmetic
feedback follows reaching stores across invocations. Comparisons linking
two such updates appear in `couplings` as candidates for carry or borrow
analysis. These relationships do not prove a particular word layout.

`groups` lists logical register families, timing state, streams and shared
inputs. A role is a hypothesis about the visible uses of a declaration.
Dynamic array lanes can be conflated. A lookup can also be a mutable buffer
outside the observed play graph. Only unambiguous copy chains propagate a
state alias to a temporary. Display substitutions may omit declarations from
other files or macro definitions and must never replace build inputs.


## Related analyses

`wayward-eagle cursors player.c -I include` returns per-function cursor
candidates with the load, indexed access, step and reset sites. It can
process several files. Treat the reported sites as structural evidence
and verify which candidate positions persist across calls.

### Reverse SID register taint

    wayward-eagle sid-taint -I c64 lift.c > taint.json
    wayward-eagle sid-taint -I c64 --format c lift.c > annotated.c
    wayward-eagle sid-taint -I c64 --exclude-unresolved lift.c > filtered.json

The entry defaults to `cgen_play`. Set `--entry play` to change it. Each
bit in a mask represents a possible register at $D400 plus the bit index.
Each of three voices occupies seven offsets. The last four bits are the
shared filter and volume registers. In comments, `v012` groups the same
registers of voices 0, 1 and 2. Input to the analysis is generated C.

* `value` follows data feeding a write, including the write itself.
* `control` follows branch and conditional selection, including the
  predicates that schedule execution of called functions.
* `address` follows register selection and subscripts used in the slice.
* `guard` is a subset of control. It starts at a local predicate directly
  selecting a value-producing operation and follows its data inputs.
  It excludes additional scheduling dependencies through callers.

The counts overlap. Each play-reachable, nonempty CFG vertex except an
uninitialized declaration counts once across call contexts. The JSON
retains zero masks. An unattributed site can still have observable effects.
C comments combine masks by physical line and skip existing comments and
continuations. They are a reading aid for generated lifts.

The analysis links the exit back to the play entry, solves reaching stores,
then propagates register bits backward to a fixed point. Direct calls
separate contexts by immediate call site. Deeper call histories merge.
A dynamic array store may reach any lane of that array. Constant lanes and
scalar assignments overwrite earlier definitions of the same location.
Arguments, return values, local copies and branch dependencies participate
without requiring a recognized arithmetic shape.

Only standalone direct `io_write` calls seed the analysis. Constant addresses
identify individual registers. Dynamic offsets can tag all three voices.
`--exclude-unresolved` drops seeds with unsupported offsets, retaining
constant, initializer and stride evidence. Initializers can change and
stride alone does not prove bounds. Calls with unrecognized addresses
stay in the report. Pointer aliases, unrelated views of the same buffer,
indirect calls, opaque memory effects and expression evaluation order can
lose or add dependencies. These masks are unsuitable as deletion proofs.

### Arithmetic across play calls

    wayward-eagle sid-recurrences -I c64 --exclude-unresolved lift.c > groups.json
    wayward-eagle sid-recurrences -I c64 --exclude-unresolved --format c lift.c > groups.c

This analysis uses the same entry and register options as `sid-taint`.
It seeds the next play entry with surviving exit definitions. For each
candidate write it intersects backward data paths with forward paths
from reads of that incoming definition. A group requires addition and
subtraction on separate arms of a common branch. Grouping uses the typed
subscript, including uniquely forwarded lane parameters. Fields that
share arithmetic or have coupled data and control under a shared selector
can appear together. The signs describe C operators. In particular, a
subtraction may subtract the old accumulator from another operand.

`selectors` includes tests that enable only one direction. Decrementing
feedback linked to tests of the update or its inputs appears in
`counters`. A write guarded by a matching counter test is a candidate
reload. `other_writes` includes possible setup sites in other functions
accessing that array. Those sites may refer to different lanes.

`control` includes transitive dependencies. `shared_tests` lists conditions
with required branch arms on paths to operations in multiple groups.
Group numbers index the JSON array. Arms are zero-based CFG successor
indices, with true first for ordinary conditions. These are candidates
for shared scheduling, and can also include early exits and loop guards.
The pass makes no timing or path feasibility claim. Dynamic lanes may
alias, and a matching expression can change value across invocations.
