# USE Statement — Implementation Deep Dive

> Parent: [`module.md`](module.md) | Absorbed: 3 specs

## 1. USE Variants

```fortran
USE MODNAME                    ! import all public symbols
USE MODNAME, ONLY: X, Y        ! import only X, Y
USE MODNAME, ONLY:              ! import nothing (module init only)
USE MODNAME, REN => LOCALNAME  ! rename on import
```

## 2. Code Generation

```cpp
namespace _use_modname = modname;  // all
// For ONLY: using modname::x; using modname::y;
// For RENAME: auto& localname = modname::ren;
```

## 3. Module Initialization
Module-level initialization code runs once at startup via `__attribute__((constructor))`.
