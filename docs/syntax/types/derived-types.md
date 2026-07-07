# Derived Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 7 specs

## 1. Type System

| Fortran | C++ |
|---------|-----|
| `STRUCTURE /NAME/ ... END STRUCTURE` (DEC) | `struct NAME { ... };` |
| `TYPE :: NAME ... END TYPE` (F90) | `struct NAME { ... };` |
| `RECORD /NAME/ var` (DEC) | `NAME var;` |
| `TYPE(NAME) :: var` (F90) | `NAME var;` |

## 2. Lexer
- `STRUCTURE` → DEC extension keyword
- `RECORD` → DEC extension keyword
- `TYPE` → F90 keyword (context-dependent: also used for TYPE declarations)

## 3. Parser

### DEC STRUCTURE/RECORD
```fortran
STRUCTURE /POINT/
  REAL X, Y
END STRUCTURE
RECORD /POINT/ P
```
Parser produces structure definition + record declaration.

### F90 TYPE
```fortran
TYPE :: POINT
  REAL :: X, Y
END TYPE
```
Parser produces `TypeDef` AST node with member declarations.

### Nested Types
Types containing other derived types: parser recursively resolves member types.

## 4. AST
```
TypeDef {
  __type__: TypeDef,
  name: "POINT",
  members: [
    Declaration { name: "X", type: "REAL" },
    Declaration { name: "Y", type: "REAL" }
  ]
}
Declaration { __type__: Declaration, name: "P", type: "POINT" }
```

## 5. Code Generation

```cpp
struct POINT {
    f2c_real x;
    f2c_real y;
};
POINT p;
p.x = 1.0f; p.y = 2.0f;
```

### CHARACTER Fields in Derived Types
```cpp
struct EMPLOYEE {
    f2c::fstring<20> name;
    f2c_integer id;
};
```

### Type Equivalence
When EQUIVALENCE involves derived type members, struct offset is added to
the COMMON buffer offset.

## 6. Edge Cases

### Operator Overloading for Derived Types
```fortran
INTERFACE OPERATOR(+)
  MODULE PROCEDURE add_points
END INTERFACE
```
See [`f90-features/operator.md`](../f90-features/operator.md).

### STRUCTURE as Variable Name
When `STRUCTURE` or `RECORD` is used as a variable name (not keyword), parser
uses context to disambiguate.
