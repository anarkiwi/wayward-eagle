# Rewrites

`wayward_eagle.c.reduce` rewrites a `c_ast.FuncDef`:
`reduce_function(fd, noreturn, status, taken, outer)` returns `[FuncDef]`, each piece `static` and
named apart from `taken` and every name `fd` mentions, the original last (`reduce_unit` and
`wayward-eagle reduce` do this for every function of a file, taking the file's names; see
[the C layer](c.md#reducing)).

Every access to a volatile object is behaviour (C11 5.1.2.3p6), so no rewrite drops, adds,
merges or reorders one (`wayward_eagle.c.volatiles`). A variable is volatile when its type
spells `volatile` anywhere (the object, an element, a pointee), names a typedef or a
`struct`/`union` that does, or, from `reduce_unit`, clang's type of it does; such a variable
is never folded, propagated, dropped as a dead store, retyped or counted anew, never passed to
or returned from a piece, and an expression reading one is no *pure* expression (computed from
variables and constants alone) and has an effect, which nothing is moved across.

`cost(items, depth)` counts SonarSource's rules: an `if`, loop or `switch` one plus its depth,
an `else if`, an `else` and a `goto` one. A function is

1. prepared ([below](#preparing-and-finishing)) and refined (`refine.refined`, then
   `refine.Rotation` with widening, [below](#refinement));
2. with its *outlined joins* (`wayward_eagle.c.outline`): at each top-level label every goto
   to which lies in one statement before it, the code between that statement and the label
   (holding no label), which the sunk tails below cannot put on the two paths falling to
   the label, becomes a function returning nothing (`NAME_xK`, made as an extraction is)
   whose call is sunk in its place, the label and its gotos gone and what follows the label
   staying in the function, where that keeps the cognitive complexity or lowers it; a label
   `sections` cuts the function at stays. The joins stay outlined only where the pieces step 3
   then cuts (`reduce.joins_outlined`) hold fewer gotos or less cognitive complexity, summed,
   and more of neither, than the pieces it cuts the function into as it is;
3. cut by `reduced` into functions (`Piece`: name, parameters, statements, and what each
   returns: nothing, `STATUS` an exit code, or a variable), with the section names and the
   status variables it added, applying in order:

| Rewrite | Applies to | Result |
|---|---|---|
| `sections` | a function returning nothing, at a top-level label no variable is used across, no goto crosses but into it, and no `return` before it skips (one after a call that never returns does not) | each section its own function (`NAME_K`), called in turn |
| `tails` | a function returning nothing, from its last top-level label back, each label nothing after it jumps back before | a function of the statements to the next label (`SECTION_LABEL`), taking the variables live into it; each goto to it its call and a return |
| `flattened` | an `if` whose `else` ends in a jump and whose `then` does not, where that costs less | tested the other way, the jumping arm first |
| `ending` (`guarded`, loop bodies) | a function's or loop body's last `if`, or one whose arm leaves before the rest | one arm leaves first by `return` or `continue`, the other after it at the outer level, wherever that costs less once the moved statements end the level in turn |
| `extracted` | (no piece taking or returning a volatile variable; `sections` and `tails` neither cut where a piece would take one) a function above `THRESHOLD` (25, SonarQube's default for C), or longer than `SIZE` statements (60: about one printed page, rule 4 of Holzmann's *Power of Ten*) | while above `THRESHOLD`, and for one longer than `SIZE` while any block's extraction saves complexity (how many statements are left outside the blocks decides none of them), the nested block whose extraction saves the most, its call site counted, becomes a function (`PIECE_xK`) taking the variables live into it that the rest of the function mentions: one leaving by one kind of exit (`return`, `break`, `continue`) returns whether it took it and its call is tested (`if (f(..)) return;`), or, when every path through it leaves by that exit (or ends in a call that never returns), returns nothing and its call is followed by the exit (`f(..); return;`), one leaving by several returns a code its call stores in `PIECE_xK_k` and tests per exit, and one setting one variable live wherever control goes on leaving it returns it (`v = f(..);`, taking `v` too when a path through it leaves `v` unset). A block a goto outside enters, that falls into the next case, that returns from a function returning a value, or that both leaves early and sets a variable live after it, stays. | In a piece returning exit codes, a block every path of which returns is extracted to `return f(..);` returning the same codes, and a block returning constants on some paths takes each as an exit of its own (`if (f(..)) return c;`).

4. finished: each piece refined again (without widening), then copies propagated,
   single-use temporaries folded, dead stores and unreached statements dropped, trailing jumps trimmed, and parameters pruned
   ([below](#finishing)).

Every rewrite of step 3 lowers the cost, so each terminates.

## Refinement

`refine.refined` rewrites each statement list, nested lists first:

| Rewrite | Applies to | Result |
|---|---|---|
| `common` | the same statement (structurally) leading or ending every arm of an `if`/`else if`/`else` chain ending in `else`, or of a `switch` with a `default` (a `switch` arm's trailing `break` aside), the arms not all alike; never a label, an empty statement or a fall into the next case | leading: moved before it when the conditions store nothing, hold no comma and call nothing, the statement stores no variable they read, and, when they read more than the function's own variables (parameters and locals: a global, an array, a member, a dereference, a call), it stores only those and calls nothing; in a `switch`, not a `break` nor one holding a `break` of it; when a condition reads a volatile, the statement touches none. Ending: moved after it; in a `switch`, only when no arm leaves it by an inner `break` or falls into the next. A lone `if` left with an empty first arm tests the other way. |
| `_jumped` | an `if` with no `else` whose then arm ends in a jump, the statements after it in its list taken as its other arm | the statements leading both (the jump never) moved before it, under `common`'s conditions for a leading statement | Neither it nor `common` moves a statement before the `if` where that puts it right after a statement it already follows elsewhere in the function (a repeated sequence).
| `sequenced` | an infinite loop (`for (;;)`, `while (1)`) whose body is `A; if (c) { S; continue; } T`, with `T` always leaving the loop by `break` or `return`, no `continue` of it in `T`, no `break` of it in `A` or `S`, and no label or goto in the loop, where that costs less | `for (;;) { A; if (!c) break; S }` then `T`, each `break` of the loop ending `T` (or an arm of an `if` ending it) dropped; an `if` before `T`'s end with one arm ending in `break` and the other going on to statements that leave by `return`, tested for that other arm first, holding the rest |
| `shaped` | a loop whose condition stores or holds a comma | `for (;;)` evaluating it in statements: a comma's operands in turn, `a && b` as `if (!a) break;` then `b`; for a `do` loop, at the end and only with no `continue` |
| | an infinite loop whose body starts with `if (c) break;` | `while (!c)` (a `for` with an init or step keeps them and tests `!c`) |
| | an infinite loop, no init or step, whose body ends with `if (c) break;` and holds no `continue` of it | `do ... while (!c);` |
| `counted` | `while (c)` with a variable `v` that `c` reads and does not store (dewolf's rules, relaxed from DREAM++'s): the last statement before the loop mentioning `v` is `v = e;`, `e` not reading `v`; the statements between hold no label and no jump out, and, when there are any, `e` reads only the function's own variables, none of which they store; one statement storing `v` alone (`v = ..`, `v op= ..`, `++v`) ends every path of the body that continues (past its end, through the arms of an `if` ending it, or before each `continue`); the body stores `v` nowhere else; no label or goto in the loop; `v` not volatile | `for (v = e; c; step)`, the step dropped from the body |

`refine.Rotation` then makes each loop testing its exit before the steps ending its body a
`for` testing at the head:

- shapes: `for (;;) { B; if (x) break; S }` with no `continue` of the loop in `B`, or
  `do B while (c && (S, k))` with `k` a nonzero literal (`x` is `!c`; `B` may `continue`);
  `S` one or more statements each storing one variable a value of variables and constants;
- `x` reads exactly one variable `v` and constants; one statement of `S` stores `v`, from `v`
  and constants; `B` does not store `v`; the last statement before the loop mentioning `v`
  sets it as `counted` requires, to a constant (so `v` is not volatile); the other variables `S` stores are dead
  after the loop; no label or goto in the loop;
- `v` live after the loop: allowed only when no `break` of the loop is in `B`, and `v = last;`
  follows the loop.

The head condition is derived exactly. With `v`'s declared type (8 or 16 bits) and C's
integer rules under a 16-bit `int` and again under a 32-bit `int` (`wayward_eagle.c.ints`:
literal types, integer promotions, usual arithmetic conversions, wrapping on conversion,
signed overflow, division by zero and bad shifts undefined), `v` runs from its init: at each
value the body runs, `x` is evaluated, and if false the step gives the next value. This
yields the values `v` holds on each run of the body, `v0 .. vm` (`x` first true at `vm`), and
the value `e` one more step would give. The first run is bounded by the number of values of
the type, the second by the first's length; the sequences must agree, or the loop stays.

A head condition `H` is exact when `H` holds at every `vi` and fails at `e`, in both models.
The candidates are comparisons of a side `f`, either `v` itself or an operand reading `v` of
a comparison in `x`, with a literal, over the values `f(v0) .. f(vm), f(e)`:

- when they strictly rise: `f < f(e)` and `f <= f(vm)`; when they strictly fall: `f > f(e)` and
  `f >= f(vm)` (an ordered comparison only when the sequence is monotone without wrapping);
- when `f(e)` lies above them all: `f < max + 1` and `f <= max`; below them all: `f > min - 1`
  and `f >= min` (a count down to 0 wrapping to the type's top);
- `f != f(e)` when `f(e)` is none of the others.

Each candidate is checked by evaluation, and the one kept prefers, in order: a literal that
appears in `x`, an ordered comparison over `!=`, a literal not below zero, `v` over another
side, a strict comparison.
So `v = 2; for (;;) { ..; if (v == 0) break; v = v - 1; }` over a `uint8_t` gives
`v < 3` after extraction (and `int8_t` below before it), and
`do { .. } while ((int8_t)v > 0 && (v = v - 1, 1))` from 2 gives `(int8_t)v >= 0` there.

When no candidate exists (the values wrap to one already taken: `v = 0`, step 2, exit at
`0xFE`), or the values with `e` neither rise nor fall (a count down to 0 wrapping to the
top), and, before extraction, nothing but the loop and its init mentions `v`, it is no
parameter, dead after the loop, never under `sizeof`, and its type promotes to `int` in both
models, `v` is retyped (`refine.narrowed`), each read giving the value it gave:

1. a byte not *exposed* (`refine.exposed`: read by no call's argument and no array
   subscript in the body, and taken as a parameter by no piece cut from it) is an `int8_t`
   when that type holds its values and the value one step past them, the step exact there
   in both models and the values rising or falling to it: `for (int8_t v = 2; v >= 0; v = v - 1)`;
   a piece taking a counter so retyped as a parameter has the function cut again with it
   exposed;
2. else a byte keeps its type and leaves at `v != e`, `e` the value past its last:
   `for (uint8_t v = 2; v != 0xFF; v = v - 1)`;
3. else `v` is declared `int` when the sequence, recomputed in `int`, holds the same values;
   the head then tests the unwrapped values (`v <= 0xFE`), and where one existed must then
   rise or fall.

## Preparing and finishing

A whole function is prepared and finished thus:

- each local declaration becomes the assignment of its initializer, its type kept; each piece
  declares the variables it uses in the innermost statement list that sets them before each
  read, at the first assignment when that is a statement of the list, in a `for`'s init when
  that loop alone mentions it, else at the list's start;
- a `switch` arm falling into the next ends in `__attribute__((fallthrough));`, so falling off
  an arm's end leaves the switch; when rendered, such an arm gets a `break;`;
- an `else` holding one `if` is an `else if`, an empty `else` none;
- a function whose locals cannot move between functions (`static`, an array, an initializer
  list, its address taken, one name of two types), or holding a computed `goto`, is left as
  it is.

`lockstep.lockstepped` then folds a `for` loop's counters into one. The loop's init sets the
variable its condition reads alone; each of two or more steps stores one variable from itself
and constants; the body stores and addresses none of them; each other counter's last mention
before the loop sets it to a constant (`counted`'s rule). Every counter's type promotes to
`int` in both models; none is volatile. The body's run count comes from the condition's counter as above, and
each counter's values over those runs are evaluated in both models, which must agree. A
counter `u` stepping by one with distinct values is the loop's counter; each other one dead
after the loop whose values are `a + b * u` over the runs (`b` from the first two) is read as
that, cast to its type unless every value needs no wrapping. The head is `u`'s, chosen as above
from `u` alone; before extraction, when its head would wrap and the rule above holds of it
(no parameter), `u` is retyped by the same three cases, exposed when it or a counter folded
into it is. Of the choices of `u`, the one folding the most counters wins, then an ordered
head over `!=` (a byte rising or falling to the value past its last, retyped, counting as
ordered), then the loop's own counter. So
`v2 = 2; for (v1 = 0x62; v1 != 0xCF; v1 = v1 - 0x31, v2 = v2 - 1) { w(v1); w(v2); }` gives
`for (uint8_t v2 = 2; v2 != 0xFF; v2 = v2 - 1)`, reading `0x31 * v2` for `v1`, and
`for (int8_t v2 = 2; v2 >= 0; v2 = v2 - 1)` when neither is passed out.

### Finishing

Over each piece's control flow graph (`wayward_eagle.c.listflow`: a node per expression
evaluated, a call to a `noreturn` function ending its path; liveness, available copies,
reachability):

- a copy `v = u`, neither volatile, `u` a variable of `v`'s type or an integer literal whose value `v`'s type
  holds and which promotes to `int` in both models, is read in place of `v` wherever it is
  available (on every path the last store to `v` is that copy and `u` is not stored since),
  when it is available at every read of `v` it reaches and no such read is in an expression
  storing `u`, or storing `v` other than as `v = ..` not storing it again;
- *single-use temporaries folded* (`wayward_eagle.c.fold`, dewolf's expression propagation):
  a store `v = e;` (a statement) to a local, not volatile, is dropped and `e` read in place of `v` at the
  one read of `v` it reaches, when
  - `e` stores nothing, holds no comma, does not read `v` and touches nothing `volatile`;
  - that read is reached by no other store to `v` and not from the entry without it, and
    is not in a loop the store is not (it runs once each time the store does);
  - nothing on a path between them stores what `e` reads (a local `e` reads, or `v`), nor,
    when `e` reads memory (anything but a local; naming a file-scope array reads nothing),
    calls or stores to memory; when `e` calls or stores to memory, the read is the very
    next evaluation and is not under `&&`, `||`, `?:` or a comma;
  - the rest of the use's expression, but what acts after the read (the calls and stores
    enclosing it), does not clash with `e` the same way, and the read is not under `sizeof`;
  - the value is the same: the read's context converts it to `v`'s type (a store `x = v`
    to an object of that type, an argument to a parameter of that type, a `return` from a
    function returning it), or `v`'s type holds every value `e` may take (its range from
    C's conversions over the types of locals and of `outer`'s objects, arrays and
    functions' returns) and either the context needs only the value (a converted one as
    before, a condition, an operand of `!`, `&&`, `||`) or `e`'s type promotes as `v`'s
    does, in both data models;
  - the use's expression then holds at most `fold.SIZE` (24) nodes, and the function's
    cognitive complexity does not rise;

  repeated until none applies (one fold may open another, folding a chain into its end);
- *stores into tail calls* (`wayward_eagle.c.argue`): `v = e;` right before a call nothing
  runs after (a `return;` follows it, or it ends a function returning nothing) that takes the
  local `v` alone as one argument and reads it nowhere else, the parameter being of `v`'s
  type (its qualifiers too), `v` not volatile, is dropped and the call takes `e` there; neither `e` nor the other arguments may
  have an effect or touch anything `volatile` (`e` may read `v`: the value it had);
- *arithmetic shifts* (`wayward_eagle.c.shifts`): under an `if` whose condition reads one
  `uint8_t` variable `x` alone and holds exactly when its top bit is set (or exactly when it
  is clear), checked over all 256 values in both models, with `x` stored in neither arm and
  never addressed, the negative arm's `(x >> n) ^ M` or `(x >> n) | M` (`n` from 1 to 7, `M`
  the top `n` bits) is `asr8(x, n)`, `x` not volatile, and then so is the other arm's `x >> n`. An arm ending in
  a jump with no `else` has the statements after the `if` as its other arm. `HELPERS` holds
  `asr8`'s definition (the 6502's `EOR #$FF; LSR; EOR #$FF`) and `helpers(functions)` names
  those a function's pieces call; `reduce_function` returns their definitions (`is_helper`)
  before its pieces, and `reduce_unit` keeps each with the first function calling it;
- *comma conditions split* (`wayward_eagle.c.split`): an `if` with no `else` whose condition
  is `A && (S, B)` becomes `if (A) { S; if (B) T }`, the expressions `S` of the comma
  statements in order; `!(A || (S, B))` is `!A && !(S, B)`, and `!(S, B)` tests `!B` after
  `S`. Each expression is evaluated once, in the same order and under the same tests; a
  chain of such operands splits in turn;
- *undone steps* (`wayward_eagle.c.undo`): an `if` an arm of which ends in a step
  `L = L + k` (`k + L`, `L - k`, `+=`, `-=`, `++`, `--`; `k` an integer literal), followed
  straight away by the step of `L` by `-k`, has both go, the undo put at the end of each
  other arm control falls off (an empty `else` arm given it, an arm ending in a jump
  nothing); `L` is a local, or a file-scope object of `outer`, of an unsigned integer type
  in both data models (so the steps cancel modulo its width), or an element of an array of
  one indexed by pure expressions not reading the array, no name in it `volatile` or of
  unknown type. An `if` left with only its `else` arm is negated; one left with no arm and
  a pure condition goes;
- *byte tests narrowed* (`wayward_eagle.c.ranges`): under an `if` whose condition reads one
  8-bit variable `v` alone (calling and storing nothing; `v` never addressed, not `volatile`),
  defined and the same at each of `v`'s values in both models, a test of `v` alone in an arm
  (an arm ending in a jump with no `else` has the statements after the `if` as its other
  arm), reached before `v` is stored or a label is, in a nested list holding neither, is the
  comparison `v OP k` (`OP` one of `<`, `<=`, `>`, `>=`, `==`, `!=`) of fewer nodes that agrees
  with it at every value the outer test lets into that arm, in both models: a literal of the
  test first, then its operator, an ordered comparison over `!=`, `k` not negative, strict.
  A test holding at all of those values or at none stays;
- *`switch` arms merged* (`wayward_eagle.c.cases`): adjacent arms of a `switch` whose bodies
  are the same tree and end in a jump, with no fall into the next case in them, are one arm
  holding all their labels in order (`case 3: case 4: { break; }`); an arm whose last
  statements are the whole body of the next arm (more than its jump, holding no label), after
  statements that fall off their end, keeps those statements and falls into the next arm
  (`case 1: { w(1); __attribute__((fallthrough)); } case 3: { w(q); break; }`);
- *carry chains as sums* (`wayward_eagle.c.carry`, unless `carries=False`), in each piece after
  it is finished, then temporaries folded again; each over locals typed `uint8_t` that one
  piece alone mentions and none takes, none volatile, and kept only where it lowers the piece's cognitive
  complexity, else its statements, else its nodes:
  - a byte sum `x = a + b;` (the one store to `x`, no read before it; `a`, `b` bytes in both
    data models, by the ranges folding uses) whose carry is recomputed, `x < a` or `x < b`
    (`a > x`, ..; the operand a local unchanged since, or a constant), is widened:
    `uint16_t x = a + b;` holds the exact sum, the carry reads `x > 0xFF` (an `int` 0 or 1,
    as the comparison was), and each other read `(uint8_t)x`, uncast where its context
    converts to a byte or casts to 8 bits or fewer;
  - a widened `x = (uint8_t)t + c` (`c` 0 or 1) of a widened `t`, every carry of `x` in
    `t > 0xFF || x > 0xFF` and `t` read nowhere else, becomes `x = t + c` with each such
    `||` `x > 0xFF`, then `t`'s sum folded in where folding's order rules allow
    (`x = a + b + c`); a chain left with a carry in an `||` stays bytes;
  - `(uint16_t)(((uint16_t)H << 8 | L) + ((uint16_t)T << 8 | C)) >> 8` of bytes, with no
    effect, where its context converts it or needs only its value, becomes
    `(uint8_t)(H + T + (L + C > 0xFF))`, uncast where that context converts to a byte;
- a store to a local, not volatile, dead after it goes when its value is computed from
  variables and constants alone, none volatile, and becomes its value as a statement when that calls or stores;
- statements control never reaches go;
- a `return;` ending a function returning nothing, or ending each arm of an `if` ending it,
  goes, as does a `continue;` ending a loop body or the arms of an `if` ending it; an `if`
  left with no arms and a condition of variables and constants goes;
- *joins called* (`joined`): a status piece returning only "go on" (0) or "return" (1),
  tested by one site its caller (returning nothing) reaches through `if` arms, runs what
  follows the site to its caller's end in place of each `return 0` and returns nothing; its
  site is the call and a return, and the join's live variables (none volatile) become its parameters, until
  no piece is left so; a join holding code (a statement other than a jump, a return of a
  variable or constant, or a call of variables and constants) that would then be in two
  places (two `return 0`, or code after the site's own list its caller keeps for other
  paths) leaves the piece a status;
- *retargeted gotos* (`wayward_eagle.c.retarget`): a label right after a copy `x = y` of one
  variable to another of the same integer type in both data models (each a local, or a
  file-scope scalar spelling no `volatile` among the declarators the caller passes as
  `outer`) is moved before it, again while that applies, where `x == y` holds at every goto
  to it: on every path from the entry a copy `x = y` or `y = x` is the last store to
  either, and, when either is file-scope or a local whose address the piece takes, no call
  and no store through a subscript,
  dereference or member lies between; the copy then changes nothing on the gotos' paths;
- *sunk tails* (`wayward_eagle.c.sink`): a label every `goto` to which lies in the statements
  before it in its own list goes, the statements between the first of them and the label
  put on each path falling to it (an `if` not taken, an arm's end, before a `break` of a
  `switch` the `goto` breaks out of), each `goto` leaving, where that keeps or lowers the
  cost; a `goto` inside a loop, a label also reached from after it, or a tail holding code
  that would go on two paths (no statement of code is copied), stays;
- *joins by condition* (`wayward_eagle.c.joins`), nested lists first:
  - an infinite loop left by one `break` of its own and by gotos to one label outside it
    (none in a loop or `switch` nested in it), the statements after it ending in a jump and
    holding no label, `break` or `continue`, has them put at the `break`, each goto a
    `break`, and a goto after the loop;
  - a label every goto to which ends a path through the one `if` before it holding them
    (statements after an `if` one arm of which ends in the goto and the other is empty
    moved into that other arm) goes, the gotos with it, and the statements between the `if`
    and the label are guarded by the negation of the paths' conditions (each `&&` of the
    path's tests, `||` of the paths, negated by De Morgan's laws); where statements lie
    between, each test must have no effect, store nothing, spell no `volatile` and read
    nothing the `if` changes after it;

  each where the cognitive complexity, counted as printed (`else if`), does not rise;
- *values returned from each arm* (`wayward_eagle.c.returns`): in a function returning a
  value, a last `return v;` of a local `v`, not `volatile`, after an `if` every path through
  which stores `v` last returns each stored value where it is stored, cast to `v`'s type
  when the function returns another (a literal `v`'s type holds bare);
- *no else after a jump*: an `if` whose then arm ends in a jump or a call to a `noreturn`
  function loses its `else`, the arm's statements following the `if`, at every depth;
- *labelled pieces cut again* (`wayward_eagle.c.recut`, unless `recut=False`): a piece
  returning nothing left with a top-level label is reduced again, kept where that lowers
  both its gotos and its total cognitive complexity and adds no piece returning exit codes;
- *derived parameters* (`wayward_eagle.c.derive`): a local the function stores once, by a
  top-level `v = e;` before any statement holding a `goto` or a label, `e` arithmetic
  (`stmt.pure`: no call, no memory access, nothing volatile) of parameters it never stores, `v` not volatile, is set at the start
  of each `static` piece taking it beside every parameter `e` reads, and no longer passed;
  the caller drops its own `v = e;` once nothing in it reads `v`. So `v2 = 7 * a;` beside `a`
  makes `f_x1(a, v2)` `f_x1(a)` starting `uint8_t v2 = 7 * a;`;
- a parameter of a `static` piece it never mentions goes, with its argument in each call of
  the piece, until none is left; a parameter of the original function it never reads is
  `(void)p;`.
- *constant arguments* (`wayward_eagle.c.consts`), over the pieces of one function, until
  none applies: a parameter of a piece no call of which stores or addresses it, every call
  passing a constant for it, is that constant. The constant comes from a literal, or from the
  conditions on every path to the call (`v == K`, `!v`, through `&&`, an `if` arm, an
  earlier `if` whose other arm leaves) over variables stored once (parameters never, locals
  by their initializer), through such locals' initializers, the same in both data models:
  - one constant: the parameter goes, each read of it the constant;
  - up to two (`consts.VALUES`): a piece of one statement (`consts.INLINE`) is put in place
    of each call, the constant passed; any other is copied per value (`PIECE_K`, `K` the
    value), each call calling its value's copy, only where that strictly lowers the total
    cognitive complexity and adds no memory access (subscript or dereference);

  each rewritten piece simplified: a constant subexpression of type `int` in both data
  models becomes its value; `x + 0`, `x - 0`, `x ^ 0`, `x | 0`, `x << 0`, `x >> 0`
  (`0 + x`, ..) becomes `x` where `x` is an arithmetic result or its context promotes it;
  `K && x` and `K || x` of a constant `K` become `0` or `1` where `K` decides them, else
  `x` where only their truth is tested; an `if` of a constant condition becomes the arm it
  takes.
