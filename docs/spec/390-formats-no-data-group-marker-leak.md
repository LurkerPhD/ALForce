# fix: formats — 修复无数据项时格式化输出中\x02标记泄漏

## 问题描述

`test/formats.f` 测试案例中的两种格式产生错误输出：

1. `WRITE(6, '(2(3hdef))')` — Hollerith 重复组
2. `WRITE(6, '(2(''def''))')` — 引号字符串重复组

Fortran 预期输出均为 `defdef`，但 C++ 生成的输出为 `\x02def\x02def`（含有二进制 \x02 字符）。

根本原因：`fortran_format_to_printf()` 在生成重复格式组时插入 `\x02` 标记作为组边界，用于数据驱动的格式项（如 `%s`）在 `write_one_fmt()` 中的正确解析。但当 `write()` 调用没有数据参数（纯文字格式）时，析构函数直接输出 `pf_full` 字符串，其中包含未消费的 `\x02` 标记。

第二个差异（D/E 指数符号）由比较器的 `_normalize_line()` 自动处理，不影响 PASS/FAIL。

## 修改方案

在 `write_builder::~write_builder()` 析构函数中，当无数据项写入且首次解析格式字符串时，在设置 `trailing` 前过滤掉 `\x02` 字符。

## 变更文件

| 文件 | 说明 |
|------|------|
| `deepf2c/runtime/write.h` | 在析构函数的 `!fmt_parsed` 分支中，对 `pf_full` 去除 `\x02` 后再赋给 `trailing` |

## 测试结果

```
$ python3 run.py formats --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS formats
```

回归测试：`add_reals` 和 `array_ops` 仍 PASS。
