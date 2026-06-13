# fix: read_fmt_slash — 处理格式化 READ 中 / 编辑描述符作为记录分隔符 — 422

## 问题描述

`test/read_fmt_slash.f` 使用斜杠 `/` 作为格式编辑描述符：

```fortran
program prog
  read(5, '(i2,i3/i4,i5)') n1, n2, n3, n4
  write(6, *) n1, n2, n3, n4
end
```

在 Fortran 中，格式中的 `/` 表示"结束当前记录，跳转到下一记录"。当输入为：

```
 1 2
 3 4
```

时，Fortran 读取结果是 `n1=1, n2=2, n3=34, n4=0`。

然而在生成的 C++ 运行时中，`f2c::read()` 的格式解析直接忽略了 `/`，
将全部四个 I/O 项从同一行读取，导致 `n3=0` 而非 `n3=34`。

此外，整型字段中的内嵌空白（如 `" 3 4"` 中 i4 读取的 4 字符字段）
在 Fortran 中默认被忽略（BN/blank-nullification），
但在 C++ 端通过 `strtol()` 解析时，`strtol` 在遇到第一个空白后停止，
导致解析失败（`complete=false`）并返回 0。

## 修改方案

### 1. `_parse_record_breaks()` — 新增方法

在 `read_builder` 结构体中新增 `_parse_record_breaks()` 方法，
扫描原始 Fortran 格式字符串 `fmt` 以查找 `/` 的位置，
并将对应的 spec 索引记录到 `_spec_record_break[]` 数组中。

解析逻辑：
- 按 Fortran 格式语法扫描数据编辑描述符（I, F, E, D, A, L, G, B, O, Z）
  并计数 spec
- 遇到 `/` 时，标记 `_spec_record_break[next_spec_index] = true`，
  表示读取下一个 spec 前应先读取新记录
- 跳过控制编辑描述符（X, P, H, :, $, 字符串字面量）

### 2. `_read_next_record()` — 新增辅助方法

将"读取下一条记录"的公共逻辑（direct-access 的 fread 和 sequential 的 fgets、
EOF/错误处理、换行符剥离）抽取为 `_read_next_record()` 方法，
消除代码复制。

### 3. `operator,()` — 增加记录分隔检查

在 `operator,()` 的 <T> 模板特化中，处理每个 spec 之前检查
`_spec_record_break[item_index]` 是否为 true。
若是，则调用 `_read_next_record()` 读取新记录，并将
`_record_offset` 重置为 0。

同时将原有的"格式回退（format reversion）"代码替换为
`_read_next_record()` 调用，消除重复。

### 4. 整型字段空白处理

在整数格式读取中增加 BN/BZ 空白处理（与浮点数分支的已有逻辑一致）：

- 默认（BN/nullify）：跳过字段中的所有空白字符
- BZ 模式：将空白替换为 '0'
- 处理后的干净字符串再传递给 `strtol()` 解析

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/io.h` | `read_builder` 中添加 `_spec_record_break[32]` 数组、`_parse_record_breaks()` 方法和 `_read_next_record()` 方法；`operator,()` 中增加记录分隔检查和空白处理 |

## 测试结果

该测试从标准输入（unit 5）读取数据，属于交互式 I/O，标记为 SKIP。

已验证 C++ 程序在管道输入下的输出与 Fortran 一致：

```
$ printf " 1 2\n 3 4\n" | ./build_test/cpp_exe/f2c_read_fmt_slash_cpp
1                     2                    34
                     0
```

## 影响分析

不影响已有 PASS 案例。`_parse_record_breaks()` 仅在格式包含 `/` 时才会
标记记录分隔，对不包含 `/` 的格式无影响。整型空白处理对不含空白的
数字字符串无影响。
