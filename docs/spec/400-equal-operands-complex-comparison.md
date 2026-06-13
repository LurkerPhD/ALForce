# fix: equal_operands — complex comparison type promotion in binary expressions

## 问题描述

`test/equal_operands.f` 编译 C++ 版本时报错：

```
error: no match for 'operator==' (operand types are 'f2c_dcomplex' and 'f2c_complex')
```

原因：`--real8` 模式下，Fortran 的 `COMPLEX` 变量提升为 `f2c_dcomplex`（`std::complex<double>`），但比较表达式中的复数字面量 `(0.0, 0.0)` 默认生成为 `f2c_complex`（`std::complex<float>`），两者类型不匹配，无法直接比较。

Fortran 源码：

```fortran
SUBROUTINE SB66CS (A)
    IMPLICIT  COMPLEX (A-H,O-Z)
    DIMENSION A(*)
    IF(A(1).EQ.(0.0,0.0)) then
      print *, 111
    else
      print *, 222
    endif
    print *, A(1)
END
```

生成的有问题 C++ 代码：

```cpp
if (f2c_logical(a[(1 - 1)] == f2c_complex{0.0, 0.0})) {
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_expr_str` 方法中，处理 BinaryOp 的比较操作时，增加对 COMPLEX 字面量的类型提升逻辑。当比较的其中一侧是 `f2c_dcomplex` 类型的变量/数组元素、另一侧是 `f2c_complex` 字面量时，将字面量提升为 `f2c_dcomplex`，解决类型不匹配的编译错误。

修改位置位于已有的 HOLLERITH 字面量类型适配逻辑之后（约第 11372 行），遵循相同的模式：通过 `_get_node_name()` 获取另一侧操作数的变量名，通过 `_local_var_types` 查询其 C++ 类型，若包含 `"f2c_dcomplex"` 则将字面量字符串中的 `f2c_complex{` 替换为 `f2c_dcomplex{`。

修改后的生成代码：

```cpp
if (f2c_logical(a[(1 - 1)] == f2c_dcomplex{0.0, 0.0})) {
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | BinaryOp 比较分支中增加 COMPLEX 字面量类型提升逻辑 |
| `PROGRESS.md` | 将 equal_operands 从 build 分类移至 PASS，更新统计表 |
| `docs/spec/400-equal-operands-complex-comparison.md` | 新增 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean equal_operands
  ...
  Phase 4: Run & compare (1 tests)
      [1/1] PASS equal_operands
  ...
  Overall                   1          0          0          1       4.2s
```

**PASS** - equal_operands 编译和输出对比通过。
