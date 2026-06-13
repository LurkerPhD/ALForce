# fix: read_iostat_from_string — Internal-file READ with IOSTAT= specifier

## 问题描述

`test/read_iostat_from_string.f` 测试从 CHARACTER 内部文件读取时 `IOSTAT=` 的行为：
- 向内部文件写 `"12"` 或 `"0x"`，然后使用各种格式 (`(a1)`, `(a2)`, `(a3)`, `(i3)`, `(d6.3)`) 读取
- 对每次读取检查 `ios < 0` (EOF/record-exhaustion)、`ios == 0` (success)、`ios > 0` (error)
- 通过 `fmemopen` 从 C++ 的 `fstring<N>` 中读取已经由 `read_str()` 正确实现
- `iostat` 值在 `read_builder` 析构函数中通过 `iostat_ptr.assign()` 设置

## 修改方案

无需修改代码。已有 `runtime/io.h` 中的 `read_builder` 设施完整支持：
1. `read_str(buf, fmt)` 通过 `fmemopen` 创建 FILE\* 流，将内部文件视为记录
2. 格式化读取路径通过 `_parse_format_specs()` 和逐项 `operator,()` 处理
3. 当记录耗尽时（格式重设后 `fgets` 返回 NULL），`end_of_file` 标志置位
4. 析构函数 `~read_builder()` 根据 `read_error`/`end_of_file`/`ferror` 状态设置 IOSTAT

关键行为对照（ifort 参考编译器）：

| 操作 | ios<0 | ios==0 | ios>0 | 说明 |
|------|-------|--------|-------|------|
| A1 from "12" | F | T | F | 正常读取 1 字符 |
| A2 from "12" | F | T | F | 正常读取 2 字符 |
| A3 from "12" (1 item) | F | T | F | 记录填充空格 |
| A3 from "12" (2 items) | T | F | F | 第二次读取时记录耗尽 → EOF |
| I3 from "12" | F | T | F | "12" → 整数 12 |
| I3,I3 from "12" | F | T | F | 第二个字段空间/空 → 0 |
| I3 for 2 vars from "12" | T | F | F | 第二个变量读取时记录耗尽 |
| D6.3 from "12" | F | T | F | "12" → 0.012 (缩放因子) |
| I2 from "0x" | F | F | T | "0x" 非整型 → 格式错误 |

## 变更文件

| 文件 | 变更 |
|------|------|
| — | 无变更 — 已有 `runtime/io.h` 中的 `read_builder` 逻辑已完整支持 |

## 测试结果

```
$ python3 run.py --run diff read_iostat_from_string --fc ifort --int8 --real8 --clean
...
  Phase 5 Compare    1       1       0       0       0     0.0s
  Overall             1       1       0       0       0     3.9s
```
