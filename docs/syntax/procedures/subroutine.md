# SUBROUTINE Subprograms — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 17 specs

## 1. Overview

```fortran
SUBROUTINE S(X, Y)
REAL X, Y
X = X + Y
END
```

## 2. Parser
- `SUBROUTINE name(args)` or `SUBROUTINE name` (no args)
- Body until END

## 3. Code Generation

```cpp
void s(f2c_real* x, f2c_real* y) {
    *x = *x + *y;
}
```

### No-Argument Subroutine
```fortran
SUBROUTINE INIT
```
```cpp
void init_() { ... }
```

### CALL Statement
```fortran
CALL S(A, B)
```
```cpp
s(&a, &b);
```

**Bug**: CALL with expression arguments: `CALL S(A+1, B)` — expression
requires temporary variable for the pointer argument:
```cpp
f2c_real tmp = a + 1;
s(&tmp, &b);
```

### Subroutine as Argument
```fortran
CALL APPLY(S, X)   ! S is a subroutine argument (dummy procedure)
```
Generates function pointer.
