# ALLOCATABLE / POINTER — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 4 specs

## 1. Overview

```fortran
REAL, ALLOCATABLE :: A(:)
ALLOCATE(A(100))
DEALLOCATE(A)
```

## 2. Code Generation

```cpp
f2c::farray<f2c_real, 1> a;
a.allocate(100);
a.deallocate();
```

### POINTER
```fortran
REAL, POINTER :: P(:)
```
```cpp
f2c::farray<f2c_real, 1> p;  // similar to allocatable
p.associate(target);           // vs allocate()
```

## 3. ALLOCATABLE in Derived Types
```fortran
TYPE MATRIX
  REAL, ALLOCATABLE :: DATA(:,:)
END TYPE
```
Struct contains `f2c::farray` member with allocation management.
