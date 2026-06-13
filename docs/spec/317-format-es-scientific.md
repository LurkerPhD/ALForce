# fix: ES format (scientific notation) in FORMAT — `es21.13` produces wrong output

## 问题描述

Fortran FORMAT 中的 `ES`（科学计数法）描述符在生成的 C++ 代码中输出错误。

测试文件 `test/format.f` 使用了 `es21.13` 和 `1pe21.13` 两种格式：

```fortran
write(6, 100) val1, val2
100 format(..., es21.13, ...)
write(6, 200) val1, val2
200 format(..., 1pe21.13, ...)
```

原始输出（ifort）中两种格式都输出归一化尾数（mantissa in [1, 10)）：

```
Value A:         1.2345678901235E+05
Value B:         9.8765432101235E+08
```

但生成的 C++ 对 `es21.13` 输出了错误的格式：

```
Value A:         0.1234567890123E+06
Value B:         0.9876543210123E+09
```

**根因**：`ES` 格式在 Fortran 中总是将尾数归一化到 [1, 10) 区间，且不受 `kP` 比例因子影响。但在现有实现中，`es` 描述符被当作普通 `e` 处理（scale=0），导致尾数被归一化到 [0.1, 1.0) 区间。

## 修改方案

### 问题定位

1. `deepf2c/runtime/write.h` 中的 `fortran_format_to_printf()` 函数在解析 `E` 格式时，仅跳过了 `S`/`N` 字符，但没有区分 `ES` 和普通 `E`，两者都使用 `\x01E` 标记存储。
2. `write_one_fmt()` 中的 `\x01E` 处理逻辑使用 `fortran_e_format()` 时传入原始的 `scale`，对于 `es21.13`（scale=0）产生了 [0.1, 1.0) 区间的尾数。
3. `1pe21.13` 正常工作，因为 scale=1 迫使尾数进入 [1, 10) 区间。

### 修改

**`deepf2c/runtime/write.h`** — 两处修改：

1. `fortran_format_to_printf()` 中，解析 `E` 格式时检测 `ES`/`EN`，使用 `\x01S`/`\x01N` 标记存储（scale fixed to 0），与普通 `E`（`\x01E`）区分。
2. `write_one_fmt()` 中，处理 `\x01S`（ES 格式）时，调用 `fortran_e_format()` 并强制使用 `scale=1`，使尾数归一化到 [1, 10) 区间，匹配 Fortran 的 ES 语义。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 在 `fortran_format_to_printf()` 中为 ES/EN 格式使用独立标记 `\x01S`/`\x01N` |
| `deepf2c/runtime/write.h` | 在 `write_one_fmt()` 中处理 `\x01S`/`\x01N` 标记，强制 scale=1 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean format
...
Phase 5: Compare — 1 tests
    [1/1] PASS format
...

# Regression check: other format-related tests still pass
$ python3 run.py --int8 --real8 --clean format format_escape ior semicolon_example
...
Phase 5: Compare — 4 tests
    [1/4] PASS format
    [2/4] PASS format_escape
    [3/4] PASS ior
    [4/4] PASS semicolon_example
```
