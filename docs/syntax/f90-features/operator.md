# F90 Operator Overloading — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 3 specs

## 1. Overview

```fortran
INTERFACE OPERATOR(+)
  MODULE PROCEDURE ADD_POINTS
END INTERFACE

TYPE POINT
  REAL X, Y
END TYPE

FUNCTION ADD_POINTS(A, B) RESULT(C)
  TYPE(POINT), INTENT(IN) :: A, B
  TYPE(POINT) :: C
  C%X = A%X + B%X
  C%Y = A%Y + B%Y
END FUNCTION
```

## 2. Code Generation

```cpp
POINT operator+(const POINT& a, const POINT& b) {
    POINT c;
    c.x = a.x + b.x;
    c.y = a.y + b.y;
    return c;
}
```

## 3. ASSIGNMENT Override
```fortran
INTERFACE ASSIGNMENT(=)
  MODULE PROCEDURE COPY_POINT
END INTERFACE
```
→ C++ `operator=` overload on struct.
