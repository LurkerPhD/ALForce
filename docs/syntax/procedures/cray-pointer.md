# Cray Pointers — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 9 specs

## 1. Overview

Cray pointer extension provides pointer-like behavior in Fortran 77.

```fortran
POINTER (P, V)        ! P is pointer, V is pointee
P = LOC(X)            ! P points to X
V = 1.0               ! sets X to 1.0
```

## 2. Parser
- `POINTER (ptr, pointee)` declaration
- `LOC()` intrinsic for getting address

## 3. Code Generation

```cpp
f2c_real* p;           // Cray pointer
f2c_real v;            // Pointee (overlay — same location as *p)
// But v is accessed as if it's at *p...
```

**Implementation**: Cray pointees are implemented via reference aliasing:
```cpp
f2c_real* p;
f2c_real& v = *p;
```

Or via macro (for cross-file):
```cpp
#define V (*p)
```

## 4. Edge Cases

### Array Pointees
```fortran
POINTER (P, A)
DIMENSION A(10)
```
A is a reference to P's target, dimensioned as an array.

### Cross-File Cray Pointers
Global Cray pointers communicated via COMMON or module.
