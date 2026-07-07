# Internal Procedures — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 6 specs

## 1. Overview

F77 has no internal procedures. F90 adds CONTAINS section:
```fortran
PROGRAM MAIN
  CALL SUB
CONTAINS
  SUBROUTINE SUB
    ...
  END SUBROUTINE
END PROGRAM
```

## 2. Code Generation

Internal procedures become static functions in the parent's C++ file.
Host variable access via reference or closure-like struct.
