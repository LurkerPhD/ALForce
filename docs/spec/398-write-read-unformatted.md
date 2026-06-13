# fix: write_read_unformatted — 未格式化 I/O 的 fstring 首空格与 CMPLX 精度修复

## 问题描述

`test/write_read_unformatted.f` 是一个未格式化（unformatted）I/O 测试，先写入多种 Fortran 数据类型到文件，再读取并打印。转换后的 C++ 存在两个差异：

1. **CHARACTER*2 输出首空格缺失**：Fortran 输出 ` Ab`（前导空格为记录首的 carriage control），C++ 输出 `Ab`（无前导空格）。
2. **CMPLX 精度丢失**：`cmplx(6.3, -7.4)` 在 `--real8` 下应返回 `complex*16`，但 C++ 代码生成使用了 `cmplx_float`（单精度转换），导致精度损失。

## 修改方案

### 问题 1：fstring 记录首空格

`f2c::write(6)` 的 `write_one_default()` 中对 `fstring<N>` 类型的处理未在 `first=true`（记录第一个元素）时添加前导空格。Fortran 的列表导向输出（`write(6, *)`）每个记录都以空格开头（传统 carriage control）。`char` 类型通过 `write_default_fp()` 已自动带前导空格，但 `fstring` 有独立的分支未添加。

**修改**：在 `write_one_default()` 的 fstring 分支中，当 `first` 为 `true` 时添加 `fprintf(fp, " ");`（记录首空格）。

### 问题 2：CMPLX 在 `--real8` 下应使用 `cmplx_double`

`ast_nodes.py` 中 `FORTRAN_INTRINSIC_TO_C` 固定将 `CMPLX` 映射为 `f2c::cmplx_float`，该函数将参数强转为 `f2c_r4`（float）。当 `--real8` 启用时，默认 REAL 为 8 字节，`cmplx(6.3, -7.4)` 应返回 `complex*16`。

**修改**：在 `codegen/generator.py` 的 `_expr_str()` 函数中，对 `CMPLX` 添加特殊判断：当 `self.real_width == 8` 时，使用 `f2c::cmplx_double` 替代默认的 `f2c::cmplx_float`。

## 变更文件

| 文件 | 修改 |
|------|------|
| `deepf2c/runtime/write.h` | `write_one_default()` 的 fstring 分支：添加 `first==true` 时记录首空格 |
| `deepf2c/codegen/generator.py` | `_expr_str()` CMPLX 处理：当 `real_width == 8` 时使用 `cmplx_double` |
| `PROGRESS.md` | 统计表 DIFF+1→PASS+1，条目移至 ✅ 区 |

## 测试结果

```text
$ python3 run.py --fc ifort --run diff write_read_unformatted --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS write_read_unformatted
```

回归测试：`add_reals`, `add_strings`, `and`, `allocatable`, `complex`, `unformatted_experiments` 均 PASS。
双编译器验证：gfortran 下 `write_read_unformatted` 同样 PASS。
