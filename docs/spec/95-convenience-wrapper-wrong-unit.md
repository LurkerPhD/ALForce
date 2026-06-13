# Fix: Convenience wrapper uses wrong unit variable — function name as argument

## Problem

`test/function_calls_with_its_name_as_arg.f` failed with **C++编译失败**:

```fortran
      function ifun(iarg)
      ifun = 12
      call sub(ifun, iarg)
      end

      subroutine sub(n1, n2)
      write(6, *) n1, n2
      end

      program prog
      y = ifun(34)            ! 先计算
      write(6, *) y           ! 再打印
      end
```

The C++ build failed with:
```
error: too many arguments to function 'f2c_integer ifun_(void*)'
    return F2C_ABI_PROC(ifun)(&n1, &n2);
```

The generated header's convenience wrapper for `IFUN` had 2 parameters `(n1, n2)` — taken from `sub`'s parameter list instead of `ifun`'s single parameter `(iarg)`.

## Root cause

In `_generate_header()`, the convenience wrapper section had a copy-paste bug. The code correctly found the function unit via `funit = next((u for u in units if u.get("name") == fname), None)`, but then used the outer-scoped `unit` variable (which held the last-processed unit from the ABI entry loop — in this case `sub`) instead of `funit`:

```python
fret = unit.get("return_type", "")   # Should be funit
fret = _scan_function_body_return_type(unit, fname)  # Should be funit
func_units.append((fname, unit))     # Should be funit
```

This caused the convenience wrapper to inherit `sub`'s parameters `(n1, n2)` for the `ifun` wrapper, instead of using `ifun`'s own parameter `(iarg)`.

## Fix

Change three references from `unit` to `funit` in the convenience wrapper section of `_generate_header()`:

- Line ~10794: `unit.get("return_type", "")` → `funit.get("return_type", "")`
- Line ~10796: `_scan_function_body_return_type(unit, fname)` → `_scan_function_body_return_type(funit, fname)`
- Line ~10802: `func_units.append((fname, unit))` → `func_units.append((fname, funit))`

## Files changed

- `deepf2c/codegen/generator.py`: Changed `unit` to `funit` in 3 places in the convenience wrapper section of `_generate_header()`

## Test results

```
python3 run.py function_calls_with_its_name_as_arg --int8 --real8 --clean --fc ifort
```
```
Phase 4: Run & compare (1 tests)
    [1/1] PASS function_calls_with_its_name_as_arg
  Overall                  1       1       0       0       0     3.6s
```

```
python3 run.py function_calls_with_its_name_as_arg --int8 --real8 --clean --fc gfortran
```
```
Phase 4: Run & compare (1 tests)
    [1/1] PASS function_calls_with_its_name_as_arg
  Overall                  1       1       0       0       0     1.9s
```

PASS with both ifort and gfortran. No regressions.
