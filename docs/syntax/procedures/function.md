# FUNCTION Subprograms — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: specs for function semantics

## 1. Overview

```fortran
REAL FUNCTION F(X, Y)
REAL X, Y
F = X + Y
END
```

## 2. Parser
- Type prefix (optional): `REAL FUNCTION F(...)`
- Argument list parsing
- Body: statements until END
- RETURN with no value → function returns via result variable

## 3. AST
```
FunctionDef {
  __type__: FunctionDef,
  name: "F",
  returnType: "REAL",
  args: [Arg { name: "X", type: "REAL" }, Arg { name: "Y", type: "REAL" }],
  body: [Assignment { target: "F", value: BinaryOp(...) }]
}
```

## 4. Code Generation

```cpp
f2c_real f(f2c_real* x, f2c_real* y) {
    f2c_real f_ret;
    f_ret = *x + *y;
    return f_ret;
}
```

### Argument Passing
By default, Fortran passes by reference. DeepF2C emits pointer arguments.

### Function Result Variable
The function name `F` is treated as a local variable holding the return value.

### No-Argument Function
```fortran
FUNCTION RAND()
```
```cpp
f2c_real rand_() { ... }     // empty parens in C++
```

### RESULT Clause (F90)
```fortran
FUNCTION F(X) RESULT(R)
```
Result variable is `R` instead of function name.

### ELEMENTAL (F90)
```fortran
ELEMENTAL FUNCTION F(X)
```
Scalar function that can be applied element-wise to arrays.
