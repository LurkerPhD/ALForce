# 修复 NAMELIST 与 NEWUNIT 支持

## 问题描述

`test/namelist_f90.f90` 是一个 F90 程序，使用了 NAMELIST I/O 和 `NEWUNIT=` 规范：

```fortran
namelist /input/ n_iter, tolerance, method, x, y
open(newunit=iunit, file='fable_tmp_nml90_test', status='replace')
write(iunit, nml=input)
close(iunit)
open(newunit=iunit, file='fable_tmp_nml90_test', status='old')
read(iunit, nml=input, iostat=ios)
close(iunit)
```

生成的 C++ 代码面临三个问题：

1. **`newunit` 缺失处理**：`open(newunit=iunit, ...)` 生成 `f2c::open(none)`，其中 `none` 是未定义的标识符
2. **NAMELIST WRITE 缺失**：`write(iunit, nml=input)` 生成 `f2c::write(iunit).unformatted()`，不输出 NAMELIST 格式
3. **NAMELIST READ 缺失**：`read(iunit, nml=input, iostat=ios)` 生成 `f2c::read(iunit).unformatted().iostat(ios)`，不解析 NAMELIST 格式

## 根因分析

1. **Parser 层面**：`NAMELIST` 关键字在 `parser.py` 的 `parse_statement()` 流程中未加处理，落入 `else` 分支被静默跳过。NAMELIST 声明没有生成 AST 节点，导致后续步骤无法获取 namelist 组信息。

2. **Codegen OPEN**：`_emit_io()` 中 OPEN 处理未检查 `newunit` 字段。当 `unit` 为 `None` 时，`io_value(None)` 返回字符串 `"none"`，生成无效代码。

3. **Codegen WRITE/READ**：WRITE 和 READ 处理未检查 `nml_group` 字段。按 `internal_file` 逻辑处理后落到 `not fmt` 分支，生成无格式 I/O 调用。

4. **Runtime 层面**：缺少 `newunit` 分配机制和 NAMELIST 格式化写/读的辅助函数。

## 修复方案

### 1. Parser：添加 NAMELIST 声明解析

**文件**: `deepf2c/parser/parser.py`

在 `parse_statement()` 中添加 `NAMELIST` 分支，调用新增的 `parse_namelist()` 方法：

```python
elif value == "NAMELIST":
    return self.parse_namelist()
```

新增 `parse_namelist()` 方法，解析 `namelist /group_name/ var1, var2, ...` 语法，生成 `Declaration` 节点（`var_type="NAMELIST"`），组名存储在 `common_name` 字段，变量列表存储在 `variables` 字段。

### 2. Runtime：新增 `newunit` 支持

**文件**: `deepf2c/runtime/io.h`

为 `open_builder` 结构体添加 `newunit(f2c_integer& v)` 方法：从 unit 10 开始寻找第一个空闲的单元号，赋值给 `v` 并设置 `unit`。

添加无参 `open()` 重载：返回 `open_builder(0)`，供 `newunit()` 动态指定 unit。

### 3. Runtime：新增 NAMELIST 辅助类

**文件**: `deepf2c/runtime/namelist.h`

新增 `namelist_write_builder` 类，提供 `add(name, value)` 模板方法写入 NAMELIST 格式输出。析构时自动写出 `/\n` 结尾并 flush。

新增 `namelist_read_builder` 类，提供 `add(name, value)` 模板方法从 NAMELIST 格式文件中解析值。构造函数跳过 `&GROUP_NAME` 头部行，析构时设置 `iostat`。支持整数、浮点数和 fstring 类型的解析。

入口函数 `f2c::write_namelist(unit, group)` 和 `f2c::read_namelist(unit, group)`。

通过 `common.h` 包含 `namelist.h`。

### 4. Codegen：收集 NAMELIST 组信息

**文件**: `deepf2c/codegen/generator.py`

在 `__init__` 中添加 `_namelist_groups` 字典。在 `_emit_program` 中扫描 body 收集 NAMELIST 声明：
- key: 组名（小写）
- value: 变量名列表（小写）

### 5. Codegen：处理 OPEN `newunit`

在 `_emit_io()` OPEN 分支中检测 `newunit` 字段，生成：
```cpp
f2c::open().newunit(iunit).file(...).status(...);
```

### 6. Codegen：处理 NAMELIST WRITE/READ

在 `_emit_io()` WRITE 分支中检测 `nml_group`，查表获取变量列表，生成：
```cpp
f2c::write_namelist(unit, "group").add("var1", var1).add("var2", var2);
```

在 READ 分支中同理，生成：
```cpp
f2c::read_namelist(unit, "group").add("var1", var1).add("var2", var2).iostat(ios);
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/parser/parser.py` | 新增 `parse_namelist()` 方法；在 `parse_statement()` 中添加 NAMELIST 分支 |
| `deepf2c/codegen/generator.py` | 新增 `_namelist_groups` 收集；修改 OPEN/WRITE/READ 的 `_emit_io` 处理逻辑 |
| `deepf2c/runtime/io.h` | `open_builder` 添加 `newunit()` 方法；添加无参 `open()` 重载 |
| `deepf2c/runtime/namelist.h` | 新增文件：`namelist_write_builder`、`namelist_read_builder` 及入口函数 |
| `deepf2c/runtime/common.h` | 添加 `#include "namelist.h"` |

## 验证

- `test/namelist_f90.f90`：从 ❌ C++编译失败 → ✅ PASS
- 已有 PASS 测试无回归
