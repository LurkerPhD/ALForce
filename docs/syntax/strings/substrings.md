# CHARACTER Substrings — Implementation Deep Dive

> Parent: [`index.md`](../index.md)

## 1. Overview

```fortran
C(2:5) = 'ABCD'    ! substring assignment
C(I:J)              ! substring reference
```

## 2. Code Generation
```cpp
f2c::substr_copy(c, 8, 2, 5, "ABCD", 4);
// or:
f2c::fstring_ref sub(c, 2, 5);  // reference to substring
```

## 3. Edge Cases

### Substring of Array Element
`A(I)(2:5)` → substring of character array element `A(I)`.

### Out-of-Bounds Substring
Fortran semantics: runtime check optional. ALForce does not bounds-check by default.
