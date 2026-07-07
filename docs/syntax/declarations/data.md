# DATA Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 12 specs

## 1. Overview

DATA initializes variables at compile/load time (like C static initialization).

```fortran
DATA A, B /1.0, 2.0/
DATA N /42/, (ARR(I), I=1,3) /10, 20, 30/
```

## 2. Parser

### Syntax
```
DATA varlist /valuelist/ [, varlist /valuelist/] ... /
```

### Implied-DO in DATA
`(ARR(I), I=1,3)` — parser expands into explicit index iteration.

### Repeated Values
`3*0.0` → three copies of 0.0. Parser expands during value list processing.

## 3. AST
```
DataStmt {
  __type__: DataStmt,
  items: [
    DataItem {
      names: ["A", "B"],
      values: [Number(1.0), Number(2.0)]
    }
  ]
}
```

## 4. Code Generation

```fortran
DATA X /1.0/
```
```cpp
f2c_real x = 1.0f;  // static initialization
```

### Implied-DO Expansion
Implied-DO generates equivalent explicit assignments:
```cpp
for (f2c_integer i = 1; i <= 3; ++i) { arr(i-1) = ...; }
```

## 5. Edge Cases

### DATA in BLOCK DATA
Block data subprograms → `f2c::block_data_init()` with `__attribute__((constructor))`.

### DATA Before Type Declaration
```fortran
DATA X /1.0/
REAL X
```
Implicit typing resolved during semantic pass. Type propagates to the DATA variable.

### Complex Values in DATA
See [`types/complex.md`](../types/complex.md#parser) for complex negation in DATA.

### DATA with Array/Namelist
Value list length must match declared dimensions.

### DATA and SAVE
DATA initialization implies SAVE (static storage). DeepF2C emits `static` for initialized locals.
