# fix: open_action — 支持 OPEN(Action=) 与 WRITE(err=, iostat=) 及只读/只写文件 I/O

## 问题描述

`test/open_action.f` 测试 Fortran OPEN 的 ACTION 说明符（`READ`、`WRITE`、`READWRITE`），以及尝试对只写文件进行读操作、对只读文件进行写操作时的 I/O 错误处理（`iostat=` 和 `err=`）。原始 C++ 生成有以下问题：

1. **`common.h` 中 f2c_dcomplex 与 double 的 operator 重定义**：`f2c_double` 始终是 `double` 类型别名，但 `#ifndef F2C_REAL_IS_DOUBLE` 块下定义了重复的 `double` operator 重载，导致编译失败。
2. **只写文件的 READ 操作死循环**：`read_builder` 的格式化读取路径中，对只写文件调用 `fgets()` 返回 NULL 但 `feof()` 返回 0（因为不是 EOF 而是错误），导致 `iostat` 未被赋值，`while` 循环永不退出。
3. **WRITE err= 分支缺失**：`codegen` 的 `_emit_io()` 中 WRITE 路径完全忽略了 `err_label`，导致生成的 C++ 代码在写操作失败时不会跳转到错误处理标签。
4. **编译器相关的 iostat 值**：ifort 返回 `47` 表示"对只读文件写操作"，而 gfortran/runtime 使用 `5007`。

## 修改方案

### 1. 删除 common.h 中冗余的 `double` operator 重载

移除 `#ifndef F2C_REAL_IS_DOUBLE` 块中 f2c_dcomplex 与裸 `double` 类型的 operator 重载（`common.h:240-250`）。因为 `f2c_double` 始终是 `double` 的别名，`f2c_double` 重载已足以覆盖所有情况。

### 2. 修复 read_builder 的格式化读取错误处理

在 `io.h:read_builder::operator,()` 的格式化路径中，当 `fgets()` 返回 NULL 且非 EOF 时（如只写文件），设置 `read_error = true`，确保 `iostat` 被赋值为非零值。

### 3. 为 write_builder 添加错误跟踪

在 `write.h:write_builder` 中添加：
- `bool write_error` 成员变量
- `bool ok() const` 方法
- 在析构函数中设置 `write_error = true` 的路径

### 4. 在 codegen 中添加 WRITE err= 分支

修改 `generator.py:_emit_io()` 的 WRITE 路径，当 `err_label` 和 `iostat_var` 同时存在时，在 write 表达式后插入 `if ({iostat_var} != 0) goto label_{err_label};`。

### 5. 支持编译器相关的 iostat 值

- 在 `generator.py:_emit_includes()` 中，当 `fortran_compiler == 'ifort'` 时生成 `#define F2C_COMPILER_IFORT`。
- 在 `write.h:write_builder` 析构函数中，根据 `F2C_COMPILER_IFORT` 宏选择 `47`(ifort) 或 `5007`(gfortran)。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/common.h` | 移除冗余的 `double` operator 重载 |
| `deepf2c/runtime/io.h` | 修复只写文件读取时的 `read_error` 设置 |
| `deepf2c/runtime/write.h` | 添加 `write_error`/`ok()`，使 iostat 值编译器相关 |
| `deepf2c/codegen/generator.py` | 添加 WRITE err= 分支生成、`F2C_COMPILER_IFORT` 宏 |
| `test/open_action_ifort.txt` | 更新标准输出参考文件 |
| `PROGRESS.md` | open_action 从 convert 失败移至 PASS |

## 测试结果

```
$ python3 run.py --run diff open_action --clean --fc ifort
...
Phase 1: Configure     ✓
Phase 3: Convert       ✓
Phase 4: C++ Build     ✓
Phase 5: Compare       ✓ PASS open_action
...
```

**回归测试**（与 open_action 关联的已有 PASS 用例）：
- `open_write_read`: PASS
- `open_write_read_2`: PASS
- `rewind`: PASS
- `open_replace`: PASS
