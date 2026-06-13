# fix: integer-list-directed-field-width — 整数列表导向输出的字段宽度与换行对齐

## 问题描述

`test/array_declaration_2.f` 测试 Fortran 中 `DIMENSION` 重声明 + `PRINT*,` 数组输出:

```fortran
      program prog
        integer a(2, 2), b
        dimension b(2,2)
        b = 23

        a = b

        print*, a
      end
```

生成的 C++ 代码在 `--int8` 模式下使用 `F2C_FMT_INTEGER`（`" %21ld"`）输出整数，该格式产生 22 字符宽度的字段（1 前导空格 + 21 字符格式化字段）。而 gfortran 实际使用 21 字符字段宽度（无前导空格）。同时，写缓冲区使用 `line_width = 80`（ifort 默认值），而 gfortran 的换行宽度远大于 80。

这两种差异导致：
1. Fortran（gfortran）将所有值输出在同一行
2. C++ 输出在 3 个值后换行

```
Fortran: 23                   23                   23                   23
C++:     23                    23                    23
                                  23
```

相同问题影响 `array_declaration_1` 及其他 50+ 含整数列表导向输出的测试。

## 修改方案

### 1. `deepf2c/runtime/write.h` — `write_one_default()` 整数输出

将 `write_one_default()` 中整数的输出方式从调用 `write_default_fp()`（使用带前导空格的 `F2C_FMT_INTEGER`）改为直接使用 `fprintf()` 配合不带前导空格的格式：

```cpp
// 修改前：调用 write_default_fp，使用 F2C_FMT_INTEGER(" %21ld")
write_default_fp(fp, val);

// 修改后：直接 fprintf，格式不含前导空格
fprintf(fp, "%21ld", (int64_t)val);
```

Fortran 列表导向输出中，第一条记录的第一个字段不应该有前导空格。整数格式化字段自身（I21）的右对齐填充已提供足够的字段间视觉间隔。

### 2. `deepf2c/runtime/write.h` — `col_pos` 更新

将整数的列位置更新从 22 改为 21（`--int8` 模式），非 `--int8` 模式从 13 改为 12。

### 3. `deepf2c/runtime/write.h` — `line_width` 编译器条件化

将固定 80 的换行宽度改为根据编译器选择：

```cpp
#ifdef F2C_COMPILER_IFORT
    static constexpr int line_width = 80;  // ifort 默认
#else
    static constexpr int line_width = 132; // gfortran: 较大默认值
#endif
```

`F2C_COMPILER_IFORT` 宏由 `codegen/generator.py` 在 `--fc ifort` 时自动生成。

### 4. `deepf2c/runtime/write.h` — 估计值调整

将整数换行估计值从 22 改为 21，与 21 字符字段宽度匹配。

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/runtime/write.h:1009` | 将 `line_width` 改为编译器条件化（ifort=80, gfortran=132） |
| `deepf2c/runtime/write.h:1284` | `est` 默认值从 22 改为 21 |
| `deepf2c/runtime/write.h:1316` | 非 `--int8` 模式 `est` 从 13 改为 12 |
| `deepf2c/runtime/write.h:1364-1374` | 整数输出从 `write_default_fp()` 改为直接 `fprintf()`，格式不含前导空格 |
| `deepf2c/runtime/write.h:1373` | `col_pos` 更新从 22 改为 21（`--int8`） |
| `deepf2c/runtime/write.h:1375` | `col_pos` 更新从 13 改为 12（非 `--int8`） |

## 测试结果

```
$ python3 run.py array_declaration_2 --int8 --real8 --clean --fc gfortran
...
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     3.5s

$ python3 run.py array_declaration_1 --int8 --real8 --clean --fc gfortran
...
  Overall                  1       1       0       0       0     3.2s
```

全量回归测试（gfortran, `--int8 --real8`）：
- 修改前：461 PASS, 135 DIFF
- 修改后：502 PASS, 85 DIFF
- 新增 PASS 50 个，无新增 FAIL/DIFF
