# DO Loops — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 9 specs

## 1. Overview

```fortran
DO 100 I = 1, N
  ... body ...
100 CONTINUE
```

## 2. Parser

### Labeled DO
`DO label var = start, end [, stride]` — terminated by `label CONTINUE`.

### DO-WHILE
`DO WHILE (condition)` — body until condition false.

### END DO (F90)
```fortran
DO I = 1, N
  ... body ...
END DO
```

### Infinite DO
`DO` with no loop control → infinite loop, exited via EXIT or GOTO.

## 3. AST
```
DoLoop {
  __type__: DoLoop,
  label: 100,
  var: "I",
  start: Number(1),
  end: Reference("N"),
  stride: null,       // default 1
  body: [...]
}
```

## 4. Code Generation

```cpp
for (f2c_integer i = 1; i <= n; ++i) {
    L100:  // labeled CONTINUE goes here
    // body
}
```

### DO Loop Semantics
Fortran DO always executes at least once (loop body evaluated before end test).
DeepF2C matches this: `for` loop with `<=` condition.

### CONTINUE as Terminator
Label on CONTINUE → loop target. Label on any statement → works too.

## 5. Edge Cases

### Nested DO with Same Label
```fortran
DO 10 I = 1, N
  DO 10 J = 1, M   ! ERROR: same terminal label
```
Parser detects duplicate terminal labels.

### DO with GOTO Exit
`GOTO 200` inside DO → exits loop. Valid in F77.

### Shared CONTINUE
Two DO loops sharing a CONTINUE terminal — disallowed (ambiguity).

### CYCLE / EXIT (F90)
`CYCLE` → next iteration. `EXIT` → exit loop. See f90-features.
