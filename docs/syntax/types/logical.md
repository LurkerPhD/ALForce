# LOGICAL Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 7 specs

## 1. Type System

| Fortran | C++ | Size |
|---------|-----|------|
| `LOGICAL` | `f2c_logical` | 4 or 8 bytes (`-DF2C_INTEGER_IS_I8` affects size) |
| `LOGICAL*1` / `LOGICAL(1)` | `f2c_logical1` | 1 byte |
| `LOGICAL*4` / `LOGICAL(4)` | `f2c_logical` | 4 bytes |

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
f2c_logical flag;          // LOGICAL
f2c_logical1 flag1;        // LOGICAL*1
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

`f2c_logical` is affected by `F2C_INTEGER_IS_I8`. Use `f2c_logical_t` when
interfacing with external Fortran code where the ABI size must match exactly.

## 7. Edge Cases

### LOGICAL*1 in COMMON
Single-byte logicals in COMMON blocks require careful offset calculation.
Size = 1, alignment = 1.

### LOGICAL Array in I/O
List-directed output of LOGICAL arrays produces column-formatted T/F characters.
