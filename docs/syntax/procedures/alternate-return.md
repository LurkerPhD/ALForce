# Alternate Returns — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 2 specs

## 1. Overview

```fortran
CALL SUB(X, *100, *200)   ! *label = alternate return specifier
```
Inside SUB:
```fortran
RETURN 1   → jumps to *label_1 (i.e., label 100)
RETURN 2   → jumps to *label_2 (i.e., label 200)
RETURN     → normal return
```

## 2. Parser
- `*label` in CALL argument list → alternate return specifier
- `RETURN n` → return with branch

## 3. Code Generation

```cpp
// Call site
switch (sub_(x, &&label_100, &&label_200)) {
    case 0: break;
    case 1: goto label_100;
    case 2: goto label_200;
}

// Subroutine returns integer indicating which alternate return to take
int sub_(f2c_real* x, void* alt1, void* alt2) {
    return 1;  // RETURN 1 → go to alternate target 1
}
```

**Bug**: `RETURN` with no argument returns 0, but gfortran vs ifort differ in
how the return value is communicated (register vs stack). DeepF2C must match
target compiler ABI.
