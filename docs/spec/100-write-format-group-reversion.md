# fix: write_format — format group reversion, tab in string literals

## 问题描述

`test/write_format.f` 包含大量复杂 FORMAT 测试用例，涵盖：
- 嵌套分组格式的 reversion（格式回退）
- 带重复因子的分组（如 `2(i3,i4)`）
- 不带重复因子的分组（如 `(i3,i4)`）
- 深层嵌套分组（如 `((i2,(i3,(i4))))`）
- 分组之间的字面常量（如 `2(i2,i3,'_')` 中的 `_`）
- `$` advance='no' 格式
- 字符串字面量中的 tab 字符
- 复杂隐含 DO 循环与 FORMAT 结合

转换后 C++ 输出与 ifort Fortran 输出不一致。

## 修改方案

### 1. Format Group Reversion（write.h）

**核心问题**：Format 回退（format reversion）的规则是：格式耗尽后，退回到最内层的重复因子 > 1 的分组。若无此类分组，退回到格式规范开头。

**实现**：在 `fortran_format_to_printf()` 中嵌入分组标记字节：
- `\x02` — 顶层分组，repeat > 1，始终作为回退点
- `\x03` — 顶层分组，repeat == 1，作为备选回退点
- `\x04` — 分组迭代间边界，记录迭代尾部字面常量
- `\x06` — 嵌套分组，repeat == 1，不作为回退点

运行时解析器（`write_one_fmt`）跟踪最后一个 `\x02`/`\x03` 位置作为 `data_spec_start`，回退时从此处恢复格式处理。

### 2. 迭代间字面常量（write.h）

分组迭代间的字面常量（如 `2(i3,i4,'_')` 中的 `_`）需要在回退后的新 record 中重新输出。使用 `iter_trailing` 和 `group_size` 跟踪，在析构函数中检测完整的组迭代后输出。

### 3. Tab 字符保留（lexer.py）

Fortran 固定格式中，字符串字面量内的 tab 字符不应展开为空格。修改 tab 展开逻辑，使其识别字符串上下文，只有在字符串外的 tab 才展开。

### 4. 分组 marker 泄露防护（write.h）

析构函数中处理无数据项写入时，需清除所有分组 marker 字节，避免泄漏到输出中。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 修改 `fortran_format_to_printf` 的分组标记发射逻辑；修改 `write_one_fmt` 的分组标记解析逻辑；更新析构函数中尾部文本输出逻辑；增加 `iter_trailing`/`group_size`/`has_repeat_group` 字段 |
| `deepf2c/lexer/lexer.py` | 修改字符串字面量外的 tab 展开逻辑，保留字符串内的 tab |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean write_format
...
[1/1] PASS write_format
Overall                  1       1       0       0       0     3.9s
```

同时运行回归测试 `add_reals`, `write`, `write_real`, `write_star`, `write_advance`, `write_implied_do_1`, `write_implied_do_2`, `formats` 全部 PASS。
