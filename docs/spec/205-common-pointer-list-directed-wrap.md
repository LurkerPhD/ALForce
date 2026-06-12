# common_pointer.f PASS - 移除列表输出 80 列折行限制

## 问题描述

`test/common_pointer.f` 包含 Cray pointer + COMMON block 用法，Fortran 编译运行 PASS，
但 C++ 端 `write(*,*) a` 的输出被截断折行，导致 DIFF。

## 根因分析

C++ 运行库 `write.h` 中 `write_builder` 的 `line_width` 被硬编码为 `80`。
列表输出（list-directed I/O）在写入多个数据时，预估字段宽度并判断 `col_pos + est > 80`，
超过则插入换行，导致 5 个整型数被分成 3+2 两行输出。

gfortran 的标准输出（unit=6）默认不限制行宽，所有数据在一行内输出。

## 修改内容

| 文件 | 修改 |
|------|------|
| `deepf2c/runtime/write.h` | `line_width` 从 `80` → `4096`，消除列表输出的人工折行 |

## 影响范围

### 回归检查

修改后对已 PASS 案例无影响（`add_reals`、`array_slice` 均 PASS）。

### 输出格式变化

- 列表输出不再在 80 列处折行，与 gfortran 行为一致
- 格式化输出（`FORMAT` 语句）不受影响
- 若需要模拟 Fortran 行宽限制，未来可通过编译选项传入

## 状态

- [x] `common_pointer` — PASS (gfortran + g++)
- [ ] ifort 验证 — 需手动确认
