# CHARACTER Assignment — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Character Assignment Rules

```fortran
CHARACTER*8 C
C = 'HELLO'     ! right-padded with spaces
C = A           ! truncated if A > 8; padded if A < 8
C(2:5) = 'AB'   ! substring assignment
```

## 2. Code Generation

```cpp
f2c::assign(c, 8, "HELLO", 5);       // pad to 8
f2c::assign(c, 8, a, a_len);         // truncate/pad
f2c::substr_assign(c, 8, 2, 5, "AB", 2);
```

## 3. Edge Cases

### CHARACTER*1 Assignment
`C = 'X'` → single character, no padding needed.

### Left-Truncation
`CHARACTER*3 :: C; C = 'ABCDEF'` → Fortran takes leftmost 3 chars.
