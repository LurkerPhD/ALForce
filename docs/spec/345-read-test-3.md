# fix: read_test_3 — Internal-file CHARACTER READ with A-format and END= specifier

## 问题描述

`test/read_test_3.f` 测试从 CHARACTER 内部文件读取的组合场景：
- `WRITE(buf, '(a2)') "12"` 写入 `"12"` 到 2 字符内部文件
- `READ(buf, '(a3)') buf3` 以 `(a3)` 格式读取到 2 字符变量 buf3
- `READ(buf, '(a3)') buf33` 以 `(a3)` 格式读取到 3 字符变量 buf33
- `READ(buf, '(i3,i3)', end=10) k, l` 读取两个整型，记录耗尽触发 END= 跳转到 label 10

关键行为（ifort 参考编译器）：当从 2 字符的 `buf` 以 `(a3)` 格式读取时，字段宽度超过记录长度，实际读取到 2 个字符后填充空格至 3 字符，再截断至目标变量长度。

## 修改方案

无需修改代码。已有 `runtime/io.h` 中 `read_builder` 的已有功能完整支持：
1. `read_str(buf, fmt)` 通过 `fmemopen` 创建 FILE\* 流
2. `(a3)` 格式自动处理字段宽度超出的填充行为
3. `END=` 说明符已在 `read_end` (#338) 修复中完整支持
4. `read_iostat_from_string` (#342) 已验证 `(a3)` 从短记录读取的行为

## 变更文件

| 文件 | 变更 |
|------|------|
| — | 无变更 — 已有 `runtime/io.h`/`codegen/generator.py` 逻辑已完整支持 |

## 测试结果

```
$ python3 run.py read_test_3 --fc ifort --int8 --real8 --clean
...
  Phase 5 Compare    1       1       0       0       0     0.0s
  Overall             1       1       0       0       0     4.4s
```
