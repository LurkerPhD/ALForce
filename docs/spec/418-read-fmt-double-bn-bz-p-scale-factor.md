# fix: BN/BZ blank handling and P-scale factor in formatted F-format READ — 418

## 问题描述

`test/read_fmt_double.f` 使用了带 `BN`（Blank Nullification）、`BZ`（Blank Zero）和 `P`（scale factor）修饰符的 F-format READ 语句。
生成的 C++ 代码未处理这些修饰符，导致输出与 ifort 不一致。

**Fortran 源码（`test/read_fmt_double.f`）**：
```fortran
character buf*9
buf = '1 34'
read(buf, fmt='(bnf3.0)') val    ! BN: blanks ignored → "13" → F3.0 → 13.0
write(6, *) val
read(buf, fmt='(bzf3.0)') val    ! BZ: blanks as zero → "103" → F3.0 → 103.0
write(6, *) val
buf = '1234'
read(buf, fmt='(1pbnf3.0)') val  ! 1P BN F3.0 → "123" → 123.0 * 10^(-1) = 12.3
write(6, *) val
read(buf, fmt='(-1pbnf3.0)') val ! -1P BN F3.0 → "123" → 123.0 * 10^(1) = 1230.0
write(6, *) val
```

**生成的 C++（修复前输出的部分错误值）**：
```
C++ 输出:                           ifort 输出:
12.0000000000000      (行6)        12.0000000000000     (行6)
0.120000000000000     (行7)        13.0000000000000     (行7)
0.120000000000000     (行8)        103.000000000000     (行8)
0.120000000000000     (行9-12)     12.3000000000000     (行9)
                                   1.23000000000000     (行10)
                                   1230.00000000000     (行11)
                                   12300.0000000000     (行12)
```

**三大问题**：
1. **BN/BZ 未实现**：`(bnf3.0)` 中 BN 应跳过空格（`1 3`→`13`），但 field 直接传 `"1 3"` 给 `strtod` 导致 parse 失败
2. **Decimal scaling 不正确**：`(bnf3.2)` 对 `"12.4"` 提取 3 字符 `"12."`，由于 `"12."` 含显式小数点，不应应用 d=2 缩放（实际却除以 100 得到 0.12）
3. **P-scale factor 未实现**：`(1pbnf3.0)` 中的 1P 完全被忽略

## 修改方案

### 1. 添加空白模式和比例因子状态

在 `read_builder` 结构体中增加两个字段：

```cpp
int _blank_mode = 0;   // 0=default, 1=BN, 2=BZ
int _scale_factor = 0; // P scale factor (e.g., 1 for 1P, -1 for -1P)
```

### 2. 修改格式预扫描循环

在 `_x_skip` 预扫描循环中解析 BN/BZ 和 signed P 修饰符。新增逻辑：
- `b`/`B` 后跟 `n`/`N` → `_blank_mode = 1`
- `b`/`B` 后跟 `z`/`Z` → `_blank_mode = 2`
- `+kP`/`-kP`/`kP` → `_scale_factor = ±k`

同时支持负的 scale factor 写法（如 `(-1pbnf3.0)`），通过 `+`/`-` 前缀符号解析。

### 3. 修改 F-format 浮点数读取逻辑

替换原来的简单 `strtod` + `trunc` 缩放逻辑，改为四步处理：

**Step 1: BN/BZ 处理** — 遍历 field 字符，BN 模式跳过空格，BZ 模式将空格替换为 `'0'`

**Step 2: 检测显式小数点和指数** — 扫描处理后的 field，记录 `has_decimal` 和 `has_exponent` 标志

**Step 3: strtod 解析** — 解析处理后的 field

**Step 4: 条件缩放** —
- d-scaling：仅当 field **无显式小数点**时才除以 10^d
- P-scale：仅当 field **无显式指数**时才应用 10^(-k) 缩放

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/io.h` | `read_builder`：新增 `_blank_mode`/`_scale_factor` 字段、预扫描中解析 BN/BZ/P、F-format 读取中应用 BN/BZ 处理、正确判断小数点缩放、实现 P-scale factor |

## 测试结果

```bash
$ python3 run.py --fc ifort --run diff read_fmt_double --clean --compare-mode live
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS read_fmt_double
```

**PASS** — C++ 输出与 ifort Fortran 输出完全一致。同时回测 15+ 个现有 I/O 测试用例（`write_fmt_double`, `format_pe`, `format`, `read_test_1` 等），全部 PASS，无回归。
