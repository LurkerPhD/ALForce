# Fix: Extract real part when assigning CMPLX/DCMPLX to real variable

## 问题

`dcmplx(0.d0, 0.d0)` 返回 `f2c_dcomplex` 类型值，但当目标变量为
`f2c_r8`（REAL*8）时，C++ 类型不匹配导致编译错误。Fortran 语义是
将复数赋值给实变量时取实部。

## 修复

在 `_emit_assignment` 中，当 `val_str` 包含 `f2c::cmplx_` 且目标变量
类型不是 complex 时，自动在表达式后追加 `.r` 取实部：

```python
if 'f2c::cmplx_' in val_str:
    vt = self._local_var_types.get(tgt_key, "")
    if vt not in ("f2c_complex", ...):
        val_str = f"({val_str}).r"
```

## 影响

- New PASS: `comp_to_real`
