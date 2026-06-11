# LOGICAL Expression Output Fix

## What was fixed

`test/read_iostat_end_err_2.f` includes `write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0` where `.lt.`, `.eq.`, `.gt.` are Fortran relational operators producing LOGICAL values.

### Problem

The generator emitted comparison expressions like `(ios < 0)` which in C++ produce `bool`. When passed to `f2c::write(6), ...`, the runtime's template dispatch didn't match `bool` to the `f2c_logical` handler, so values were printed as integers (`0`/`1`) instead of Fortran-style `T`/`F`.

### Fix

In `_expr_str()`, when the operator is a relational or logical operator (`.EQ.`, `.NE.`, `.LT.`, `.LE.`, `.GT.`, `.GE.`, `.EQV.`, `.NEQV.`), wrap the result in `f2c_logical(...)`:

```python
# Before:
return f"({left} {c_op} {right})"

# After:
return f"f2c_logical({left} {c_op} {right})"
```

### Compatibility

`f2c_logical` struct has both `explicit operator bool()` (works in `if` conditions) and a dedicated `write_one_fmt` template that prints `T`/`F`. The wrapper is compatible in both contexts.
