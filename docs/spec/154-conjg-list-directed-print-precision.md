# Fix: f2c_complex list-directed output precision with --real8

## 问题

`test/conjg.f` 在 `--real8` 模式下输出比较失败。
Fortran 使用 `-fdefault-real-8` 后，`COMPLEX` (单精度复数) 的列表格式输出显示16位小数，
但 C++ 端 `f2c_complex` 的打印固定使用 `fortran_list_real<9>` (8位小数)，
导致输出不匹配：

```
Fortran: (3.0000000000000000,-4.0000000000000000)
C++:     (3.00000000,-4.00000000)
```

## 修复

`runtime/write.h` — 在 `write_default_fp` 和 `write_default_nospace_fp` 的
`f2c_complex` 分支中，根据 `sizeof(f2c_real)` 在编译期选择精度：

- 当 `sizeof(f2c_real) == 8` (即 `--real8` 模式，`f2c_real` 为 `double`) 时，
  使用 `fortran_list_real<17>` (16位小数)
- 否则使用 `fortran_list_real<9>` (8位小数)

```cpp
constexpr int cp = (sizeof(f2c_real) == sizeof(double)) ? 17 : 9;
```

## 影响

- PASS: `conjg` (原 convert失败 → DIFF → PASS)
