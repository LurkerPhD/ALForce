# LEN_TRIM Intrinsic Fix for Substring Arguments

## Problem Description

`test/len_trim.f` failed with "C++编译失败 (build)":

```fortran
character s*5
s = 'Abc'
write(*, '(2a)') s(1:len_trim(s)), 'T'
write(*, '(2a)') s(1:len_trim(s(1:4))), 'U'   ! substring inside len_trim
write(*, '(2a)') s(1:len_trim(s(1:3))), 'V'
write(*, '(2a)') s(1:len_trim(s(1:2))), 'W'
s = ' '
write(*, '(2a)') s(1:len_trim(s)), 'X'
end
```

## Root Cause

The code generator emitted `.len_trim()` as a member function call on any expression argument:

```cpp
s.substr(1, s.substr(1, 4).len_trim())  // ERROR: std::string has no len_trim()
```

`f2c::fstring<N>::substr()` returns `std::string`, and `std::string` has no `len_trim()` method. The member function `.len_trim()` only exists on `f2c::fstring<N>`.

## Fix Approach

### 1. `deepf2c/runtime/fortran_string.h`: Add free function `len_trim()`

Added two free function overloads inside namespace `f2c`:

```cpp
// For std::string (substring results)
inline size_t len_trim(const std::string& s) {
    size_t i = s.size();
    while (i > 0 && s[i-1] == ' ') i--;
    return i;
}

// For fstring<N> (delegates to member)
template<size_t N>
inline size_t len_trim(const fstring<N>& s) {
    return s.len_trim();
}
```

### 2. `deepf2c/codegen/generator.py`: Use free function instead of member call

Changed `LEN_TRIM` handling (lines 6054-6059) from:
```python
return f"{aname}.len_trim()"           # Identifier case
return f"{self._expr_str(arg0)}.len_trim()"  # Expression case
```
to:
```python
return f"f2c::len_trim({aname})"        # Identifier case
return f"f2c::len_trim({self._expr_str(arg0)})"  # Expression case
```

Also updated line 4214 to use `f2c::len_trim({str_tmp})`.

## Files Changed

| File | Change |
|------|--------|
| `deepf2c/runtime/fortran_string.h` | Add `f2c::len_trim(const std::string&)` and `f2c::len_trim(const fstring<N>&)` free functions |
| `deepf2c/codegen/generator.py` | Use `f2c::len_trim()` free function instead of `.len_trim()` member call |

## Impact

- **Status**: PASS
- **New PASS**: 1 (`len_trim`)
- **Risk**: Low — `f2c::len_trim()` overloads are backward-compatible; member function `fstring<N>::len_trim()` remains unchanged
