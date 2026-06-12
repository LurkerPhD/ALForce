# hollerith_repeat: DATA initialization with Hollerith constant in COMMON block

## 问题描述

测试用例 `test/hollerith_repeat.f` 在 C++ 编译阶段失败。Fortran 代码如下：

```fortran
subroutine foo
COMMON /IFPX1 / IBD8(100)
character*4 IBD8
DATA IBD8 /100*4H****    /

print*,'|', IBD8(11), '|'
print*,'|', IBD8(33), '|'
print*,'|', IBD8(55), '|'
print*,'|', IBD8(77), '|'
print*,'|', IBD8(99), '|'
end

program main
  call foo
end
```

其中 DATA 语句使用 Holtlerith 常量 `4H****`（100 次重复）初始化 COMMON 块中的 `CHARACTER*4` 数组。生成的 C++ 代码包含 `ibd8[0] = 4H****;`，其中 `4H****` 不是有效的 C++ 语法。

## 问题定位

`_expr_str()` 方法在处理 `Literal` 节点时没有为 `lit_type == "HOLLERITH"` 提供专门的分支，导致代码落入 `else` 分支，返回原始的字符串值（如 `4H****`）—— 这是 Fortran Hollerith 语法，C++ 编译器无法识别。

C++ 编译器报错：
```
error: unable to find numeric literal operator 'operator""H'
```

## 修改内容

### `deepf2c/codegen/generator.py`

`_expr_str()` 方法中，在 `LITERAL` 处理分支添加 `HOLLERITH` 情况，将 Hollerith 常量转换为 C++ 字符串字面量：

```python
# 在 REAL/DOUBLE/COMPLEX 分支之后、else 之前添加:
elif lit_type == "HOLLERITH":
    # Hollerith constant: extract characters and wrap as C++ string literal
    return '"' + self._hollerith_to_chars(str(val)) + '"'
```

其中 `_hollerith_to_chars()` 是已有静态方法，负责从 `4H****` 这样的 Hollerith 字符串中提取字符内容（`****`）。

## 生成代码效果

```cpp
// 修改前
ibd8[0] = 4H****;    // 编译错误

// 修改后
ibd8[0] = "****";    // 正确初始化 f2c::fstring<4>
```

## 影响范围

- 仅影响包含 Hollerith 常量表达式输出的测试用例
- 不会影响其他已有 PASS 测试
- `_hollerith_to_chars()` 返回空格补齐的字符串（Fortran 语义一致）

## 状态

- ✅ `hollerith_repeat` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
