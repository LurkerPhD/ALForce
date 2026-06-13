# FUNCTION 内部 ENTRY 语句（函数返回值入口）

## 概述

支持 Fortran FUNCTION 内部的 `ENTRY` 语句 — 函数内部通过 `Subroutine` AST 节点表示的第二入口点，需分裂为独立 C++ 函数，共享 SAVE'd 变量。

## 问题描述

`test/entry_fun_2.f` 包含一个整型函数 `ifuni` 及其入口 `ifunc`：

```fortran
integer function ifuni(init)
save num
num = init
ifuni = num
return
entry ifunc(incr)
num = num + incr
ifunc = num
end
```

该案例的问题在于：

1. **Parser 处理方式**：`entry ifunc(incr)` 被解析为 `Function` 节点 body 中的一个 `Subroutine` 节点（`__type__: "Subroutine"`），而非填入 `entries` 列表
2. **生成器未处理**：`_emit_function` 原有的 body 发射流程遇到 `Subroutine` 类型的 body 节点时直接跳过，但后续语句（`num = num + incr`, `ifunc = num`）仍在主函数体内发射，导致 `ifunc = num` 引用未声明变量
3. **SAVE 变量共享**：`num` 声明为 `SAVE`，需要在 `ifuni_` 和 `ifunc_` 两个 C++ 函数间共享状态
4. **头文件声明**：入口点需在头文件中用正确的返回类型声明（`f2c_integer` 而非 `void`）

## 转换结果

### 生成的 C++ 代码

```cpp
// Forward declaration for entry
f2c_integer ifunc_(void* _p_incr);

// Shared SAVE'd variable (file-scope static)
static f2c_integer _f2c_save_ifuni_num = {0};

// Main function: ifuni_
extern "C" f2c_integer ifuni_(void* _p_init) {
    f2c_integer& init = *static_cast<f2c_integer*>(_p_init);
    f2c_integer _result_val = {0};
    auto& num = _f2c_save_ifuni_num;   // reference to shared static
    num = init;
    _result_val = num;
    return _result_val;
}

// Entry: ifunc_ — separate function sharing the SAVE'd variable
extern "C" f2c_integer ifunc_(void* _p_incr) {
    f2c_integer& incr = *static_cast<f2c_integer*>(_p_incr);
    f2c_integer _result_val = {0};
    auto& num = _f2c_save_ifuni_num;   // reference to shared static
    num = (num + incr);
    _result_val = num;
    return _result_val;
}
```

### Fortran vs C++ 输出对比

| 调用 | Fortran (gfortran) | C++ | 一致 |
|------|--------------------|-----|------|
| `ifuni(3)` | 3 | 3 | ✓ |
| `ifunc(2)` | 5 | 5 | ✓ |
| `ifunc(7)` | 12 | 12 | ✓ |
| `ifuni(-8)` | -8 | -8 | ✓ |
| `ifunc(4)` | -4 | -4 | ✓ |
| `ifunc(-3)` | -7 | -7 | ✓ |

## 关键实现

### `codegen/generator.py`

1. **`_emit_unit`**：在调用 `_emit_function` 前扫描 Function body 中的 `Subroutine` 节点（即 ENTRY），收集 SAVE'd 变量名，先发射文件级 `static` 变量作为共享状态，再通过 `_body_entry_save_names` 参数传递给 `_emit_function`

2. **`_emit_function`**：
   - 新增 `_body_entry_save_names` 和 `_body_entry_save_types` 参数
   - 发射 `auto& num = _f2c_save_ifuni_num;` 引用别名替代局部声明
   - 跳过 SAVE 声明（已由文件级 static 替代）
   - 将 body 截断至第一个 ENTRY 之前：`main_body = body[:body_entries[0][0]]`

3. **`_emit_function_body_entries`**（新增方法）：
   - 遍历 `body_entries`，为每个 ENTRY 点生成独立的 C++ 函数
   - 使用入口点的参数列表和 body 段
   - 通过文件级 static 变量引用共享 SAVE'd 变量
   - 发射 `extern "C"` 的 `f2c_integer` 返回类型

4. **Forward declarations**：body ENTRY 使用 `ename.lower() + "_"` 格式（ABI 名称），返回类型使用父 FUNCTION 的返回类型

5. **Header generation**：body ENTRY 在头文件中声明为 `f2c_integer ifunc_(void* _p_incr);` 而非 `void`

6. **`_get_arg_temp_decl` 支持 `UnaryOp` 节点**：当函数调用的实参为负数字面量（如 `ifuni(-8)`）时，该参数被解析为 `UnaryOp`（op: `-`, operand: Literal `8`）。原 `_get_arg_temp_decl` 只处理 `Identifier`、`Literal` 和 `ArrayConstructor` 三种节点类型，遇到 `UnaryOp` 返回 `None` 导致 `TypeError`。新增 `UnaryOp` 分支：
   - 从 operand 节点推断 C++ 类型（INTEGER → `f2c_integer`, REAL → `f2c_real`, LOGICAL → `f2c_logical`）
   - 对 operand 为 `Identifier` 时，从 `_local_var_types` 查找类型
   - 使用 `_expr_str` 生成表达式（如 `(-8)`）并创建临时变量

## 受影响文件

- `deepf2c/codegen/generator.py` — `_get_arg_temp_decl` 新增 UnaryOp 分支（+30 行）

## 测试案例

- `test/entry_fun_2.f` — FUNCTION 内部 ENTRY 语句测试

## 影响状态

- `entry_fun_2`: ❌ convert失败 → ✅ PASS
- 无回归：`entry_sub_1`/`entry_sub_2`/`entry_sub_3`/`entry_and_format_label` 等 ENTRY 相关案例保持原有状态
