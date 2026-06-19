# 31: Use row()/col() member functions for array slice I/O

## 问题描述

`array_intrinsics` 测试中，`WRITE(6, *) mr(1,:)` 等整行/整列输出被生成为 `f2c::ido(...)` 循环，而非 `mr.row(1)` / `mr.col(1)` 成员函数调用。

## 解决方案

### Generator: `generator.py`
在 `_write_list_str` 的 ArrayRef 范围索引处理中增加 row/col 检测：
- 2D arr，单一范围在最后一维（dim 1）：行访问，发射 `.row(idx)`
- 2D arr，单一范围在第一维（dim 0）：列访问，发射 `.col(idx)`

### Runtime: `array_v2.h`
- `row_proxy` / `col_proxy` 增加 `data()`、`capacity()` 方法，使其可被通用 write 机制处理

### Runtime: `write.h`
- 新增 `has_size_and_bracket<T>` 编译期特征，检测拥有 `size()` 和 `operator[]` 的类型
- 通用 `operator,(const T& val)` 中增加 `has_size_and_bracket` 分支，遍历元素逐个输出
- 排除 `std::string` 和 `f2c::fstring` 以免误匹配

## 修改文件

- `deepf2c/codegen/generator.py` — write 路径 row/col 检测
- `deepf2c/runtime/array_v2.h` — row_proxy/col_proxy 添加 data()/capacity()
- `deepf2c/runtime/write.h` — has_size_and_bracket 特征 + 通用 operator 适配
