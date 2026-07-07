# EXTERNAL Declarations — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 12 specs

## 1. Overview

```fortran
EXTERNAL F, SUB
```
Declares F and SUB as externally-defined subprograms (not local variables).

## 2. Parser
- `EXTERNAL name [, name ...]`
- Marks symbol table entries as external

## 3. Code Generation

```fortran
EXTERNAL F
CALL F(X)
```

### Simple Case
```cpp
extern "C" void f_(f2c_real* x);
f_(&x);
```

### Function Return Type Unknown
When EXTERNAL declares a function but no type is given:
```fortran
EXTERNAL F
X = F(Y)       ! what type does F return?
```
Semantic pass infers type from usage, or defaults to REAL.

### External with Conflicting Type
**Bug**: EXTERNAL F later typed as REAL but F is INTEGER in callee →
ABI mismatch. Detected by semantic pass, warning emitted.

### EXTERNAL vs INTRINSIC
```fortran
INTRINSIC SQRT   ! use built-in SQRT
EXTERNAL  SQRT   ! use user-provided SQRT (overrides intrinsic)
```
