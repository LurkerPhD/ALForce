# INTERFACE Blocks — Implementation Deep Dive

> Parent: [`index.md`](../index.md)

## 1. Overview

```fortran
INTERFACE
  SUBROUTINE SUB(X)
    REAL X
  END SUBROUTINE
END INTERFACE
```

## 2. Purpose
Explicit interface declarations for external procedures. 
Generated as C++ forward declarations or `extern "C"` prototypes.

## 3. GENERIC Interface
Multiple specific procedures behind one generic name:
```fortran
INTERFACE FOO
  MODULE PROCEDURE FOO_INT, FOO_REAL
END INTERFACE
```
→ C++ function overloads.
