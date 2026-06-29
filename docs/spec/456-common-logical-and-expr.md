# common LOGICAL && expr: COMMON LOGICAL 变量的 &&/|| 运算编译修复

## 问题描述

NASTRAN-95 的 `mis/cdcmps` 模块在 C++ 转换后编译失败，错误为 `ambiguous overload for 'operator&&'`。涉及的源文件包括 `cf1fbs.f`、`cf2fbs.f`、`cfeer4.f`。

生成的 C++ 代码形如：
```cpp
if ((qpr && f2c_logical(junk == 0))) {  // cf1fbs.f
if ((qpr && !(dpmach))) {                // cfeer4.f
if ((qpr && dpmach)) {                    // cfeer4.f
```

其中 `qpr` 和 `dpmach` 的类型是 `f2c::common_ref<f2c_logical>`（COMMON 块中的 LOGICAL 变量），而 `f2c_logical(junk == 0)` 和 `!(dpmach)` 的类型是 `f2c_logical`。

现有重载包括：
- `operator&&(common_ref<f2c_logical>, common_ref<f2c_logical>)` — 通用但需要 RHS 也是 common_ref
- `operator&&(common_ref<f2c_logical>, bool)` — RHS 是 bool 时匹配

缺少的类型对：
- `operator&&(common_ref<f2c_logical>, f2c_logical)` — LHS common_ref, RHS f2c_logical 值
- `operator&&(f2c_logical, common_ref<f2c_logical>)` — reverse order
- `operator||(common_ref<f2c_logical>, f2c_logical)` — OR 运算
- `operator||(f2c_logical, common_ref<f2c_logical>)` — reverse order

## 修改

| 文件 | 修改 |
|------|------|
| `src/runtime/common.h` | 新增 4 个 `operator&&` / `operator||` 重载，处理 `common_ref<f2c_logical>` ↔ `f2c_logical` 的混合运算 |

## 新增测试

| 测试 | 内容 |
|------|------|
| `tests/fix_common_logical_and_expr.f` | COMMON LOGICAL 变量的 5 种 &&/|| 模式：`common_ref && f2c_logical(构造)`、`common_ref && !common_ref`、`common_ref || 构造`、`common_ref || common_ref`、`f2c_logical(构造) && common_ref` |

## 验证

- ✅ `tests/fix_common_logical_and_expr` — PASS (i4 / i8)
- ✅ `mis/cdcmps` — C++ 构建 + 132 基准测试全部 PASS
- ✅ 全量回归 (i4): 755 tests, 726 PASS, 0 DIFF, 0 FAIL, 29 SKIP
- ✅ 全量回归 (i8): 755 tests, 726 PASS, 0 DIFF, 0 FAIL, 29 SKIP
