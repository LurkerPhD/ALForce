# CHARACTER Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 16 specs

## 1. Overview

```fortran
CHARACTER*8 C
CHARACTER C*8
CHARACTER*(*) C      ! assumed-length (subprogram argument)
CHARACTER(LEN=8) :: C  ! F90
```

## 2. Parser
- `CHARACTER*N` → base type + length
- `CHARACTER V*N` → per-variable length
- `CHARACTER*(*)` → assumed length

## 3. AST
```
Declaration {
  __type__: Declaration,
  name: "C",
  type: "CHARACTER",
  charLength: 8
}
```

## 4. Code Generation

### Fixed-Length
```cpp
f2c::fstring<8> c;  // template with compile-time length
```

### Assumed-Length
```cpp
void sub(char* c, f2c_integer c_len);  // hidden length argument
```

### Character Assignment
```fortran
C = 'HELLO'
```
```cpp
f2c::assign(c, 8, "HELLO", 5);  // padded with spaces
```

### Concatenation
```fortran
C = A // B
```
```cpp
f2c::concat(a, a_len, b, b_len, c, c_len);
```

## 5. Edge Cases

### CHARACTER Array
```fortran
CHARACTER*8 A(10)
```
```cpp
f2c::fstring<8> a[10];  // array of fixed-length strings
```

### CHARACTER in COMMON
String lengths propagated in COMMON struct layout.

### SIZE / LEN
`LEN(C)` → `c_len` variable. `SIZE()` for arrays.
