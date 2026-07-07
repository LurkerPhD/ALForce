# CALL / Argument Passing — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 6 specs

## 1. CALL Statement

```fortran
CALL SUB(A, B, (C))
```
`(C)` → expression passing (pass by value-temp, not reference).

## 2. Argument Passing Modes

| Fortran | C++ |
|---------|-----|
| Variable: `A` | `&a` (pass by reference) |
| Expression: `A+1` | `f2c_real tmp = a+1; &tmp` |
| Paren-wrapped: `(A)` | Same as expression |
| Array element: `A(3)` | `&a[2]` |
| Array name: `A` | `a` (decays to pointer) |
| Subroutine name: `SUB` | Function pointer: `sub_` |
| Label: `*100` | `&&label_100` (alternate return) |

## 3. CHARACTER Argument Length

`CALL SUB(CH)` where CH is CHARACTER*N → hidden length argument:
```cpp
sub_(ch, sizeof(ch));  // trailing length arg
```

## 4. Expression Temporaries

**Bug**: Temporary lifetime for expression arguments — temporary must remain
valid for entire callee duration. Variables declared before the call, not inside.
