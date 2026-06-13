# 修复 F77 NAMELIST 裸组名引用 — `write(1, mynml)` 语法

## 问题描述

`test/namelist.f` 是一个 F77 固定格式程序，使用了传统 NAMELIST I/O 语法：

```fortran
namelist /mynml/ a, b, c
open(1, file='fable_tmp_namelist_test', status='unknown')
write(1, mynml)
rewind(1)
read(1, mynml)
```

生成的 C++ 输出为 `0  0 0.00`（全零），而正确的 Fortran 输出应为 `10 20 3.14`。

## 根因分析

Parser 在 `parse_io()` 中对 READ/WRITE 语句的处理逻辑为：

```
write(1, mynml)
```

1. `1` → 识别为 `unit`（`INTEGER_LIT` 分支）
2. `,` → 跳过分隔符
3. `mynml` → 识别为 `IDENTIFIER`，但后续没有 `=`，也不是 `internal_file` 上下文

**缺乏对裸组名的处理**：bare identifier 在 NAMELIST 上下文中应视为组名，但 parser 直接静默丢弃。导致 `io.nml_group` 保持空字符串 `""`，codegen 无法输出 NAMELIST 格式的读写调用，生成了 `f2c::write(1).unformatted()`。

## 修改方案

### 1. Parser：收集 NAMELIST 组名

在 `FortranParser.__init__` 中添加 `_namelist_groups` 集合。在 `parse_namelist()` 中将组名加入集合，供后续 IO 语句引用。

### 2. Parser：识别裸组名引用

在 `parse_io()` 的 READ/WRITE 分支中，当遇到 bare identifier（无 `=` 后缀、非 `internal_file` 上下文）时，检查其是否匹配已知 NAMELIST 组名。若匹配则设置 `io.nml_group = ident_value`。

```python
elif ident_value.lower() in self._namelist_groups:
    # F77-style namelist group: write(unit, groupname)
    io.nml_group = ident_value
```

## 涉及文件

| 文件 | 修改 |
|------|------|
| `deepf2c/parser/parser.py` | 新增 `_namelist_groups` 集合；`parse_namelist()` 中添加组名注册；`parse_io()` READ/WRITE 分支中添加裸组名识别 |

## 测试结果

```text
$ python3 run.py namelist --int8 --real8 --clean --fc ifort
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] namelist ... ✓
Phase 2: CMake configure ...
    ✓ Configure done
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_namelist_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS namelist
```

- `test/namelist.f`：从 ⚠ 输出不一致 → ✅ PASS
- `test/namelist_f90.f90`、`test/add_reals.f`、`test/array_ops.f` 无回归
