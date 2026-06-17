# 30: Use f2c::arr for character arrays, eliminate operator[] in generated code

## 问题描述

本地字符数组（如 `CHARACTER buf(2,3)*4`）被生成为 C 风格数组 `f2c::fstring<4> buf[2*3]`，元素访问使用 `operator[]`（如 `buf[(i-1)+(j-1)*2]`）。用户要求所有数组使用 `f2c::arr`，所有取值使用 `operator()`。

## 解决方案

### Runtime: `array_v2.h`
- `Storage` 类型改为条件类型：算术/复数/逻辑类型用 `Eigen::Matrix`，其他（`f2c::fstring<N>`）用 `std::vector<T>`
- 新增 `_is_eigen_type_v<T>` 编译期特征
- `operator()` 内部通过 `data()` 指针访问，兼容两种存储后端
- 所有使用 `Eigen` 的运算符（`+`、`-`、`*`、`/`、`>`、`<` 等）用 `_is_eigen_type_v<T>` 守卫
- 非算术类型的标量 `operator=` 使用循环赋值替代 `setConstant`

### Generator: `generator.py`
- 字符数组声明：从 `f2c::fstring<N> name[d1*d2] = {}` 改为 `f2c::arr<f2c::fstring<N>, 2> name(d1, d2)`
- 字符数组类型追踪：`_local_var_types` 改为 `f2c::arr<f2c::fstring<N>, D>` 格式
- `_expr_str` 中字符数组的多维访问路径增加 `arr<` 判断，使用 `operator()`
- DATA 初始化的字符数组使用 `arr` 构造 + 分离赋值

### Write: `write.h`
- arr 的 `operator,` 非格式化路径：`prev_char = false` 改为 `is_fstring<T>::value`，避免字符数组后多余空格

## 修改文件

- `deepf2c/runtime/array_v2.h` — 条件存储后端，`_is_eigen_type_v` 特征
- `deepf2c/runtime/write.h` — arr write 的 prev_char 修复
- `deepf2c/codegen/generator.py` — 字符数组声明/类型/访问改为 arr
