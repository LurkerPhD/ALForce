---
name: Bug report
about: Report a transpiler bug, miscompilation, or harness failure
title: "[bug] "
labels: bug
---

## Description

A clear description of the bug.

## Minimal Reproduction (Fortran)

```fortran
program repro
  implicit none
  ! paste minimal Fortran code here
end program repro
```

## Expected vs. Actual Behavior

- **gfortran / ifort output**:
- **alforce + C++ output or error**:

## Environment

- OS:
- Python version:
- Fortran compiler & version (`gfortran --version`):
- C++ compiler & version (`g++ --version` / `clang++ --version`):
