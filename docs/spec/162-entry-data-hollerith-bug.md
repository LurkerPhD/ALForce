# `entry_data_hollerith_bug` — No-param ENTRY with trailing body and HOLLERITH DATA

## 问题描述

测试用例 `test/entry_data_hollerith_bug.f` 在转换阶段失败。

```fortran
SUBROUTINE foo
IMPLICIT INTEGER (A-Z)
DATA    PLT1 /  4HPLT1/
print*,'Im foo'
GO TO 100
ENTRY bar
print*,'Im bar', PLT1
100  RETURN
END

program main
  call foo
  call bar
end
```

该用例包含两个关键特性：
1. **无参数 ENTRY** (`ENTRY bar`) — bar 是 foo 的第二个入口点，无参数
2. **HOLLERITH DATA** (`DATA PLT1 /4HPLT1/`) — 整数变量 PLT1 使用 Hollerith 常量初始化

当前转换失败原因为 `Generator._hollerith_to_chars()` 引用错误（应为 `CppGenerator`）。
修复后还需处理无参数 ENTRY 的正确代码生成——原代码将无参数 ENTRY 生成为简单别名 `bar() { foo(); }`，
但 `foo()` 体内 `GO TO 100` 会跳过 ENTRY bar 后的代码，导致输出错误。

## 问题定位

### 1. `_data_value_to_cpp()` 中类名引用错误

`generator.py` 的 `_data_value_to_cpp()` 静态方法中，`Generator._hollerith_to_chars()` 和
`Generator._hollerith_to_int_str()` 引用了不存在的 `Generator` 类名，实际应为 `CppGenerator`。

### 2. 无参数 ENTRY 的代码生成

`_emit_subroutine_entry()` 中，无参数 ENTRY 被生成为简单别名：
```cpp
void bar() {
    foo();  // 重新执行整个 foo，包括 GO TO 100
}
```

这在有代码跟在 ENTRY 后面时语义错误。`bar` 入口应只执行 `ENTRY bar` 后的代码。

## 修改内容

### `deepf2c/parser/parser.py`

在 `post_process_body_entries()` 中，为无参数 ENTRY 添加 `body_pos` 属性记录其在原始父体中的位置：
```python
stmt.body_pos = i
```

### `deepf2c/ast_nodes.py`

为 `Subroutine` dataclass 添加 `body_pos` 字段：
```python
body_pos: int = -1  # Index in parent body (for ENTRY points)
```

### `deepf2c/codegen/generator.py`

#### 修复一：类名引用错误（`_data_value_to_cpp()`）

```python
# 修改前
chars = Generator._hollerith_to_chars(h_str)
return Generator._hollerith_to_int_str(h_str)

# 修改后
chars = CppGenerator._hollerith_to_chars(h_str)
return CppGenerator._hollerith_to_int_str(h_str)
```

#### 修复二：无参数 ENTRY 的代码生成（`_emit_subroutine_entry()`）

对于无参数 ENTRY 且 `body_pos >= 0` 的情况，不再生成别名，而是从父体中提取
ENTRY 后的语句作为独立函数体：

1. 利用 `body_pos` 从父体 `parent_body[body_pos:]` 提取 ENTRY 后的代码段
   （跳过标签语句，避免跨函数 GOTO 问题）
2. 检查提取的代码段中是否引用了不属于该段的标签（GOTO），若有则回退到别名方案
3. 提取父体的声明语句作为共享变量声明
4. 从提取的代码段中收集隐式变量，使用 `_file_data_map` 处理 DATA 初始化
5. 排除模块级变量（`_module_var_names`）

## 生成代码效果

```cpp
// 修改前
void F2C_ABI_PROC(bar)() {
    F2C_ABI_PROC(foo)();  // 重新执行整个 foo，输出 "Im foo"
}

// 修改后
void F2C_ABI_PROC(bar)() {
    static f2c::data_var<f2c_integer> plt1 = 827608144;
    f2c::write(6), "Im bar", plt1;
    return;
}
```

## 影响范围

### 直接影响

- `entry_data_hollerith_bug`: **convert 失败 → PASS** ✅

### 无参 ENTRY 自动修复

- `entry_and_format_label`: 无回归（PASS）
- `entry_sub_1`: 输出不一致 → PASS（因无参 ENTRY 代码段提取正确）
- `entry_and_stmt`: C++编译失败 → DIFF（进步）
- `f90_module_for_each_entry`: 构建失败 → PASS（模块变量排除修复）
- `entry_have_goto`: 输出不一致 → 无回归（因 GOTO 外部标签回退到别名方案）
- `entry_sub_2`: 输出不一致 → 无变化（DIFF）

### 预先存在的构建失败（无影响）

- `entry_fun_2`、`entry_fun_3`、`entry_sub_3`: 预先存在的 C++ 编译失败，无变化

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/ast_nodes.py` | 修改 |
| `deepf2c/parser/parser.py` | 修改 |
| `deepf2c/codegen/generator.py` | 修改 |
| `docs/spec/162-entry-data-hollerith-bug.md` | 新增 |
| `PROGRESS.md` | 更新 |

## 状态

- ✅ `entry_data_hollerith_bug` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- ✅ `entry_sub_1` — 输出不一致 → PASS（附带修复）
- ✅ `f90_module_for_each_entry` — 构建失败 → PASS（附带修复）
