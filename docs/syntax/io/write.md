# WRITE Statement — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 23 specs

## 1. Overview

```fortran
WRITE(UNIT, FMT, IOSTAT=ios, ERR=label, END=label) [iolist]
```

DeepF2C converts WRITE to variadic `f2c::write()` calls.

## 2. Parser
- `WRITE( ... )` → control list parse: unit, format, options
- I/O list: variables, expressions, array sections, implied-DO

### Control List Parameters
| Parameter | Meaning |
|-----------|---------|
| UNIT | File unit number (integer or `*`) |
| FMT | Format specifier (label, `*`, or format string) |
| IOSTAT | Variable receiving status code |
| ERR | Label on error |
| END | Label on end-of-file |
| REC | Record number (direct access) |
| ADVANCE | `'YES'`/`'NO'` (non-advancing I/O) |

## 3. AST
```
WriteStmt {
  __type__: WriteStmt,
  unit: 6,
  fmt: "*",           // list-directed, or FormatNode
  iolist: [Expr, Expr, ...],
  iostat: "ios",
  errLabel: 900
}
```

## 4. Code Generation

### List-Directed Output
```fortran
WRITE(6, *) X, Y
```
```cpp
f2c::write(6), x, y;
```

### Formatted Output
```fortran
WRITE(6, 100) X, Y
100 FORMAT(F10.4, I5)
```
```cpp
f2c::write(6, "F10.4, I5"), x, y;   // inline format string
f2c::write(6, &fmt_100_stored), x, y;  // or stored format descriptor
```

### Non-Advancing I/O
```fortran
WRITE(6, '(A)', ADVANCE='NO') 'Enter: '
```
```cpp
f2c::write(6, "'(A)'", f2c::no_advance), "Enter: ";
```

## 5. Runtime (`runtime/write.h`)

### Operator `,` Chaining
`f2c::write(unit)`, `value1`, `value2`, `...` uses comma operator overloading:
```cpp
class write_ctx {
    f2c::file* fp;
    bool newline;
public:
    write_ctx(f2c::file* f) : fp(f), newline(true) {}
    write_ctx& operator,(f2c_real x) { /* format & write */ return *this; }
    write_ctx& operator,(f2c_integer i) { /* format & write */ return *this; }
    // ... overloads for all types
};
```

## 6. Edge Cases

### Newline Suppression
List-directed output inserts newline only after complete record (column width limit = 80).
Non-advancing skips newline entirely.

### H Format
`WRITE(6, '(1H1)')` → carriage control character `1`. See format.md.

### COMPLEX Write
See [`types/complex.md`](../types/complex.md#io) for complex list-directed width estimation.

### Write to String (Internal Write)
```fortran
WRITE(CHARVAR, FMT) values
```
Converts to write to internal string buffer instead of external unit.
