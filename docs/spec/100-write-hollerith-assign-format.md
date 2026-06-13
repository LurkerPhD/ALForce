# fix: write — Hollerith constant in assigned-format WRITE

## 问题描述

`test/write.f` 使用 `4H(a )` Hollerith 常量赋值给整数数组 `OPT`，然后通过 `WRITE(NOUT, OPT)` 使用指定的格式标签输出字符串。该测试本身已在已有 pipeline 中正确支持，但缓存的 ifort baseline `test/write_ifort.txt` 是在 `--int8` 模式下生成的（显示 64-bit 整数值 `2314885530819060008`），导致默认（非 `--int8`）diff 测试失败。

```
--- side-by-side ---
Fortran                        │ C++
OPT =    2314885530819060008   │ OPT =     539582760
Hello from Fortran 77!         │ Hello from Fortran 77!
```

## 修改方案

无代码修改。仅重新生成正确的 Fortran baseline 文件：

```bash
python3 run.py --fc ifort --clean --run fort write
```

这会重新编译 Fortran 并生成不带 `--int8` 的 baseline，使默认 diff 模式一致：

```
OPT =    539582760
Hello from Fortran 77!
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `test/write_ifort.txt` | 重新生成：移除 `--int8` 模式下生成的 64-bit 整数 baseline |
| `PROGRESS.md` | 将 `write` 从 `⚠ 输出不一致` 移至 `✅ 已完成`；更新统计表 |

## 测试结果

```text
# 默认模式（无 --int8）
python3 run.py --fc ifort --clean write
→ PASS write

# 带 --int8 模式
python3 run.py --fc ifort --int8 --real8 --clean --compare-mode live write
→ PASS write
```
