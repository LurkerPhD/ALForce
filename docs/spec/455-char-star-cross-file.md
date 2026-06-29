# 修复跨文件 CHARACTER*(*) 参数传递

## 问题描述

`gap_mapfns_entry` 测试中的 `bunpak` 函数调用了 `ERRTRC`，后者有 `CHARACTER *(*) NAME` 参数。

生成的 `gp4sp.cpp` 中：
1. 前向声明缺少 `f2c_len` 隐藏参数：`void errtrc_(void*, void*)` vs 正确的 `void errtrc_(void*, void*, f2c_len)`
2. 调用处只传了 `nam.data()`，缺少 `f2c_len` 参数
3. `common_blocks.cpp` 未加入 CMakeLists.txt 的源文件列表

## 修改的文件

- `src/codegen/generator.py`：
  - 在 `generate()` 方法中添加 Phase 0.8：全局预扫描所有文件的 CHARACTER*(*) 参数信息到 `_char_star_params`
  - 在跨文件前向声明处添加 `f2c_len` 隐藏参数（基于 `_char_star_params`）
  - 在 `_emit_call` 中修复数组参数传递：非 character 数组传递 `.data()` + `sizeof(element)`
  - 修复 `_emit_call` 中跨文件子程序缺失参数的 padding（从 `_parse_result` 查找参数定义）
  - 修复函数表达式路径中相同的数组类型判断问题（2处）
  - 存储 `self._parse_result = parse_result` 以便 `_emit_call` 等方法访问

- `tests/gap_mapfns_entry/CMakeLists.txt`：
  - 将 `common_blocks.cpp` 加入 C++ 可执行目标

- `todo.md`：更新统计和 gap_mapfns_entry 状态
