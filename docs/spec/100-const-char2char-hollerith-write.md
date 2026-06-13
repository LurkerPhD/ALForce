# const_char2char: Hollerith constant in WRITE and CALL argument

## 问题描述

测试用例 `test/const_char2char.f` 生成的 C++ 代码输出与 Fortran 基准不一致。Fortran 代码如下：

```fortran
      SUBROUTINE DEPBUG(a,b,c,d,e)
      INTEGER  b,e
      end
      program main
      INTEGER  IPOINT, IZ,NNN
      POINTER ( DYNWORKOFF4PTR, IZ(*) )
      CALL DEPBUG(4HEDGT,2950,IZ(IPOINT),NNN,3)
      write(*,*)4HEDGT
      end
```

Fortran 输出 `EDGT`，但 C++ 输出一个浮点数科学记数法（`6.98587418813548E-315`）。

两个问题：

1. **WRITE 语句**：`write(*,*)4HEDGT` 中 Holerith 常量应输出字符序列 `EDGT`，但 `_expr_str()` 将其转换为 `f2c::hollerith_to_real("EDGT", 4)`，将字节模式解释为浮点数。

2. **CALL 参数**：`CALL DEPBUG(4HEDGT,...)` 中 Holerith 常量作为参数传递时，生成了 `f2c_integer _f2c_arg_1 = f2c::hollerith_to_real("EDGT", 4);`，将 `f2c_real`（double）赋值给 `f2c_integer`（int64_t），存在窄化转换。

## 修改方案

### 1. WRITE 上下文的 Holerith 处理

在 `_write_item_expr()` 方法中，检测 HOLLERITH Literal 节点，直接输出字符串字面量：

```python
# HOLLERITH literal in write context: output characters directly
if isinstance(node, dict) and node.get("__type__") == "Literal" and node.get("lit_type") == "HOLLERITH":
    h_str = str(node.get("value", "0"))
    chars = CppGenerator._hollerith_to_chars(h_str)
    return f'"{chars}"'
```

### 2. CALL 参数类型的 Holerith 处理

在 `_emit_call()` 方法的 Literal 参数分支中，添加 `HOLLERITH` 类型处理，生成正确类型的临时变量：

```python
elif lit_type == "HOLLERITH":
    # Hollerith literal: store bit pattern as f2c_real (matches hollerith_to_real return type)
    pre_lines.append(f"f2c_real {tmp_name} = {lit_val};")
    arg_strs.append(f"&{tmp_name}")
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_write_item_expr()` 添加 HOLLERITH 检测，直接输出字符；`_emit_call()` 添加 HOLLERITH 参数类型分支 |

## 生成代码效果

```cpp
// 修改前
f2c::write(6), f2c::hollerith_to_real("EDGT", 4);  // 输出浮点数
f2c_integer _f2c_arg_1 = f2c::hollerith_to_real("EDGT", 4);  // 窄化转换

// 修改后
f2c::write(6), "EDGT";  // 输出字符 "EDGT"
f2c_real _f2c_arg_1 = f2c::hollerith_to_real("EDGT", 4);  // 正确类型
```

## 影响范围

- 仅影响 WRITE/PRINT 列表中直接使用 HOLLERITH 常量的情况
- 不影响已有 DATA 初始化的 Holerith 处理
- 不影响 `_expr_str()` 中非 WRITE 上下文的 Holerith 语义（如赋值语句中的 Holerith 仍使用 `hollerith_to_real`）
- 不影响其他 PASS 测试

## 状态

- ✅ `const_char2char` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
