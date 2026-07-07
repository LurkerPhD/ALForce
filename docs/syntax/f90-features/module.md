# MODULE / USE — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 2 specs

## 1. Overview

```fortran
MODULE MYMOD
  IMPLICIT NONE
  REAL :: X
  CONTAINS
    SUBROUTINE SUB()
    ...
    END SUBROUTINE
END MODULE

PROGRAM MAIN
  USE MYMOD
  X = 1.0   ! accesses MYMOD's X
END
```

## 2. Parser
- `MODULE name` ... `END MODULE`
- `USE name [, ONLY: list]`
- `CONTAINS` → separator for module procedures

## 3. Code Generation

### Module Variables
```cpp
namespace mymod {
    f2c_real x;
    void sub() { ... }
}
```

### USE Statement
```fortran
USE MYMOD
```
```cpp
using namespace mymod;
// X → mymod::x
```

### USE ... ONLY
```fortran
USE MYMOD, ONLY: X
```
```cpp
// Only specific names imported
// X → mymod::x
```

### Module Order Dependency
**Bug**: Modules must be compiled before files that USE them.
DeepF2C pipeline orders compilation accordingly.
