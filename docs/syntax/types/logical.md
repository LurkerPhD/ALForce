# LOGICAL Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 7 specs

## 1. Type System

The name carries the width, resolved at conversion time — no build-time macro
decides it.

| Fortran | C++ | Size |
|---------|-----|------|
| `LOGICAL` | `f2c_l4` (`-i4`) / `f2c_l8` (`-i8`) | 4 or 8 bytes |
| `LOGICAL*1` / `LOGICAL(1)` | `f2c_l1` | 1 byte |
| `LOGICAL*2` / `LOGICAL(2)` | `f2c_l2` | 2 bytes |
| `LOGICAL*4` / `LOGICAL(4)` | `f2c_l4` | 4 bytes |
| `LOGICAL*8` / `LOGICAL(8)` | `f2c_l8` | 8 bytes |

## 2. Lexer
- `.TRUE.` → token `LogicalLiteral` with value `true`
- `.FALSE.` → token `LogicalLiteral` with value `false`
- `LOGICAL` keyword → `Declaration` with type `LOGICAL`
- `LOGICAL*N` → kind parameter attached

## 3. Parser
LOGICAL variables declared as `Declaration` nodes with type `LOGICAL`.
Logical literals parse as `LogicalLiteral` AST nodes with boolean value.

## 4. AST
```
Declaration { __type__: Declaration, name: "flag", type: "LOGICAL" }
LogicalLiteral { __type__: LogicalLiteral, value: true }
```

## 5. Code Generation

### Variable Declaration
```cpp
f2c_l4 flag;               // LOGICAL
f2c_l1 flag1;        // LOGICAL*1
```

### Literals
```fortran
L = .TRUE.
```
```cpp
flag = true;
```

### Logical Operators

| Fortran | C++ |
|---------|-----|
| `.AND.` | `&&` |
| `.OR.` | `||` |
| `.NOT.` | `!` |
| `.EQV.` | `==` |
| `.NEQV.` | `!=` |

### Dot Operators — Space-Separated

**Bug**: `.NOT.` at start of line, `.EQV.` after number — parser must handle spaces around dots.
Formatter for `.NOT.x` and `.NOT. x` both resolve to `!x`.

### I/O

```fortran
WRITE(6, *) .TRUE.   → " T" (ifort: width 2)
                     → "T"  (gfortran: width 1)
```

**Bug**: L-format default width differs between compilers. Runtime uses `F2C_COMPILER_IS_IFORT`
macro to select width 2 (ifort) or 1 (gfortran).

## 6. ABI Note

The width is in the name, so nothing here depends on a build-time macro: a
bare `LOGICAL` is `f2c_l4` under `-i4` and `f2c_l8` under `-i8`, resolved
when the file is converted.

## 7. Edge Cases

### LOGICAL*1 in COMMON
Single-byte logicals in COMMON blocks require careful offset calculation.
Size = 1, alignment = 1.

### LOGICAL Array in I/O
List-directed output of LOGICAL arrays produces column-formatted T/F characters.
