# READ Statement — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 26 specs

## 1. Overview

```fortran
READ(UNIT, FMT, IOSTAT=ios, ERR=label, END=label) [iolist]
```

## 2. Parser
Same control-list parsing as WRITE. Additional `END` label for EOF handling.

## 3. Code Generation

```fortran
READ(5, *) X
```
```cpp
f2c::read(5), x;              // list-directed
f2c::read(5, "I5"), n;        // formatted
```

### END= Handler
```fortran
READ(5, *, END=999) X
```
```cpp
if (f2c::read(5).is_eof()) goto label_999;
f2c::read(5), x;
```

## 4. Runtime (`runtime/read.h`)

### Parsing
List-directed reads parse numeric/character values from the file.
Runtime detects field types and converts accordingly.

### Internal Read
```fortran
READ(STRING, *) X
```
Reads from character variable instead of file unit.

## 5. Edge Cases

### Read Past End
Returns EOF flag rather than crashing. `IOSTAT` gets negative value.

### Complex Read
`(1.0,2.0)` → parsed as two real numbers separated by comma.
