# ADJUSTR Fix: Add std::string Overload for substring Arguments

## Summary
Fixed `test/adjustr.f` C++ build failure by adding a `std::string` overload
of `f2c::adjstr()` in `fortran_string.h`.

## Root Cause

`test/adjustr.f` calls `adjustr()` on a substring expression:

```fortran
string(pos(1):pos(2)) = adjustr(string(pos(1):pos(2)))
```

The code generator produces:
```cpp
string.write_substr(pos[0], pos[1], f2c::adjstr(string.substr(pos[0], pos[1])));
```

`string.substr()` returns `std::string`, but `f2c::adjstr()` only accepted
`const fstring<N>&`, causing a C++ compilation error:

```
error: no matching function for call to 'adjstr(std::string)'
```

## Changes

### Runtime (`fortran_string.h`)
- Added `std::string adjstr(const std::string& s)` overload after the
  existing `fstring<N> adjstr(const fstring<N>& s)` template.
- The overload finds the last non-space character, pads left with spaces
  (right-justify), matching Fortran ADJUSTR behavior.

## Status
- `test/adjustr.f` — **PASS** (was C++ build failure)
