# Fix: Runtime io.h INQUIRE overloads conflict with default int types

## 问题

When compiling without `-DF2C_INTEGER_IS_I8` (default flag), `f2c_integer` is `int32_t` → `int` on Linux LP64. The overloads in `inquire_unit_builder` and `inquire_file_builder`:

```cpp
inquire_unit_builder& number(int& v);
inquire_unit_builder& number(f2c_integer& v);
```

become identical signatures, causing compilation error:
```
error: 'f2c::inquire_unit_builder& number(f2c_integer&)'
cannot be overloaded with 'f2c::inquire_unit_builder& number(int&)'
```

Affected methods: `number`, `recl`, `nextrec` in `inquire_unit_builder`, and `number` in `inquire_file_builder`.

## 修复

Guard the `f2c_integer&` overloads with `#ifdef F2C_INTEGER_IS_I8`, so they only exist when `f2c_integer` is a distinct type from `int`:

```cpp
inquire_unit_builder& number(int& v)     { number_ = &v; return *this; }
#ifdef F2C_INTEGER_IS_I8
inquire_unit_builder& number(f2c_integer& v) { number_ = reinterpret_cast<int*>(&v); return *this; }
#endif
```

## 影响范围

- `deepf2c/runtime/io.h`: 3 pairs in `inquire_unit_builder` (number/recl/nextrec), 1 pair in `inquire_file_builder` (number)
- Tests unblocked: `arg_mismatch_string`, `arg_mismatch_scalar_array`
