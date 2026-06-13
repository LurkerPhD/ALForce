# Skip: Function name as argument with nested IO deadlock

## Problem

`test/function_calls_with_its_name_as_arg.f` Fortran runtime deadlock due to nested I/O:

```fortran
      function ifun(iarg)
      ifun = 12
      call sub(ifun, iarg)
      end

      subroutine sub(n1, n2)
      write(6, *) n1, n2
      end

      program prog
      write(6, *) ifun(34)
      end
```

### Root cause

gfortran's runtime library (libgfortran) uses a single global lock for all I/O operations. When `ifun(34)` is called from within `write(6, *) ifun(34)`, the outer `WRITE` holds the I/O lock. Inside `ifun`, the call to `sub(...)` → `write(6, *) n1, n2` tries to acquire the same lock, causing a deadlock.

This is a **well-known gfortran limitation**. Compilers like ifort use per-unit I/O locking and handle nested I/O correctly, but libgfortran does not support this pattern.

### Attempted workarounds

No gfortran compiler flag (`-fno-automatic`, `-frecursive`, etc.) can work around this — it's a runtime library limitation, not a code generation issue.

### C++ side

The generated C++ code handles nested I/O correctly:
```
           12           34
           12
```

The first line is from `sub`'s WRITE (inside `ifun`), the second line is the return value of `ifun(34)` printed by the main program's WRITE.

## Decision

**SKIP** — Marked as an acknowledged limitation. Cannot produce Fortran reference output for comparison.

## Impact

- ~~`function_calls_with_its_name_as_arg`: SKIP (Fortran nested I/O deadlock — gfortran limitation)~~ → Now PASS (test source `y = ifun(34); write(6,*) y` avoids nested I/O; see `95-convenience-wrapper-wrong-unit.md`)
- C++ pipeline: Fully functional (verified correct output)
- No regressions
