# 修复 `array_intrinsics` 数组内建函数支持

## 问题描述

`test/array_intrinsics.f90` 使用了 17 个 Fortran 90 数组内建函数：
SUM, PRODUCT, MAXVAL, MINVAL, MAXLOC, MINLOC, SIZE, DOT_PRODUCT,
MATMUL, TRANSPOSE, ANY, ALL, COUNT, CSHIFT, EOSHIFT, PACK, UNPACK。

原有实现中：
1. 多数数组内建函数不在 `FORTRAN_INTRINSIC_TO_C` 映射表中，被当作外部Fortran ABI调用处理
2. 运行时库 `array_intrinsics.h` 缺少裸 C 数组的重载版本（只有 `arr1d<T>` 版本）
3. 词法分析器将 `dot_product` 错误拆分为 `do` + `t_product`（因 `DO` 是 Fortran 关键字）
4. `arr1d<f2c_logical>` 缺少与标量的比较操作符（如 `arr1d > scalar`）
5. 数组切片赋值（如 `m1(1,:)`）在列主序存储下未使用步长写入

## 修改方案

### 1. `deepf2c/lexer/lexer.py` — 修复关键字拆分

`_find_keyword_split()` 将 `DOT_PRODUCT` 拆分为 `DO`（关键字）+ `T_PRODUCT`。增加检查：若单词包含下划线（如 `dot_product`），则不进行拆分。

```python
if '_' in upper:
    return 0
```

影响：带下划线的复合标识符不再被错误拆分。

### 2. `deepf2c/runtime/array_intrinsics.h` — 添加裸 C 数组重载

为以下函数添加 `const T (&arr)[N]` 重载：
- `product`, `minval`, `maxloc`, `minloc` — 标量或 `arr1d` 返回值
- `size` — 返回 `N`
- `any`, `all`, `count` — `f2c_logical` 裸数组版本
- `cshift`, `eoshift` — 返回 `arr1d<T>`
- `pack` — 混合重载（裸数组 + `arr1d<f2c_logical>`）
- `unpack` — `arr1d<T>` 版本 + 标量 field

### 3. `deepf2c/runtime/write.h` — 添加 arr1d 写入支持

`f2c::cshift()` 等返回 `arr1d<T>` 后通过 `operator,` 传递至 `write_builder`，
但缺少 `arr1d` 特化。新增 `operator,(const f2c::arr1d<T>&)` 重载，遍历元素逐个写入。

### 4. `deepf2c/runtime/array.h` — 添加 `arr1d` 与标量比较操作符

`mask = a > 2.0` 生成 `_aw_a > 2.0` 的表达式，但 `arr1d<T>` 与 `double` 之间没有 `operator>`。
新增 `arr1d<T> > scalar`、`arr1d<T> < scalar` 等操作符模板。

### 5. `deepf2c/ast_nodes.py` — 补充内建函数映射

`FORTRAN_INTRINSIC_TO_C` 增加：
PRODUCT, MINVAL, MAXLOC, MINLOC, SIZE, ANY, ALL, COUNT,
CSHIFT, EOSHIFT, PACK, UNPACK → 对应 `f2c::` 实现

### 6. `deepf2c/codegen/generator.py` — 多处修复

- **`_expr_str` 的 FunctionCall 路径**：对已知内建函数直接返回内联调用
- **`_expr_str` 的 BinaryOp 路径**：数组操作数自动包装为 `arr1d` 视图
- **数组切片赋值**：修复 `m1(1,:)` 和 `m2(:,1)` 的列主序步长计算，从 `std::copy` 改为步长循环
- **数组写出的 ido 生成**：`[null, null]`（裸冒号 `:`）的上下界从 0 改为维度的实际界
- **赋值中的标量内建函数**：MAXLOC/MINLOC 等标量返回值的函数直接赋值而非数组拷贝

## 影响

| 文件 | 修改 |
|------|------|
| `deepf2c/lexer/lexer.py` | 关键字拆分跳过下划线单词 |
| `deepf2c/runtime/array_intrinsics.h` | 添加 20+ 裸数组/arr1d 重载 |
| `deepf2c/runtime/write.h` | 添加 `arr1d<T>` 的 `operator,` |
| `deepf2c/runtime/array.h` | 添加 `arr1d<T>` 与标量的比较操作符 |
| `deepf2c/ast_nodes.py` | 补充 12 个内建函数映射 |
| `deepf2c/codegen/generator.py` | 内联内建调用、BinaryOp 包装、切片步长、ido 界修复 |

## 测试

```bash
python3 run.py array_intrinsics --int8 --real8 --clean
```

PASS — 19 行输出完全匹配 ifort 结果。
