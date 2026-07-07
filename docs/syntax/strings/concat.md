# CHARACTER Concatenation — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Overview

```fortran
C = A // B           ! concatenation
C = A(1:3) // B(2:5) ! substring concat
```

## 2. Code Generation

```cpp
f2c::concat(a, a_len, b, b_len, c, c_len);
```

Edge cases: result length = sum of operand lengths. Overflow truncated.
