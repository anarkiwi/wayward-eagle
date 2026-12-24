# Control regions in generated C

Run the pass on a completed translation with its own headers. Use a separate
destination and compare observable output and linked size before adopting it.

```sh
wayward-eagle regions player.c -I include -o candidate.c
```

Python callers can pass a parsed unit to `wayward_eagle.c.regions.rewrite`.
It returns source bytes. The ordinary `reduce` command is independent.

## Transformations

- An integer condition known to have the same truth value in the 16-bit
  and 32-bit models can select a single compound statement. Selected
  declarations keep their scope. The proof uses the parsed macro values.
- Repeated braced calls such as `if (pos >= length) { trap(7); }` can
  share a single inline check. The failure handler must have an external,
  nonreturning void prototype with one integer argument. The condition
  is evaluated once and the reason must be an integer literal. Each
  condition and failure remains in the program. Factoring instrumentation
  can reduce the source complexity score without changing player decisions.
- A loop step or conditional arm with its own control flow can become
  an inline function. Parameters are unaliased scalar inputs definitely
  assigned at entry. A private uninitialized temporary can move when all
  its uses are inside and it is dead on entry. A loop-carried value cannot
  move this way. An early void return can become a result tested at the
  call site when that still saves nesting.

Candidate blocks form a tree of disjoint or nested source intervals.
For each block, compare its nesting savings with the sum of the best
disjoint choices inside it. On a tie prefer one call. The score charges
the caller's early-exit test and excludes guards already rewritten.

## Scope

Use flat generated C99 for GCC or Clang, with file-scope integer typedefs,
ordinary declarations, structured control flow and expression macros.
Inline helpers use the compiler's `always_inline` attribute. The pass
specialises to the headers and preprocessor configuration used for parsing.
Regenerate when those change. Exclude location-dependent macros, token
generation, local type definitions, function-sensitive builtins, nonlocal
jumps, stack introspection and code relying on a particular call stack.
Keep the generated source and included definitions together. Source
positions within a rewritten function can change.

Exact register logs compare values and order by call. They do not
establish cycle-level timing, equal linked size or identical private
state for arbitrary inputs.
