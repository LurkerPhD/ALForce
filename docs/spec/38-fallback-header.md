# 38: Fallback header generation for unparseable Fortran files

## 问题描述

当管道中某个 `.f` 文件解析失败时，整个管道中止（step3 `sys.exit(1)`），导致无法为失败文件生成 `.h`。在多文件混合编译场景下（部分转 C++、部分保留 Fortran），无法解析的 Fortran 文件需要生成 fallback header，以便已转换的 C++ 代码可以 `#include` 该 header 并声明对原生 Fortran 子程序的调用。

## 解决方案

### step3_parse.py
移除 `sys.exit(1)` — 记录错误状态后继续执行后续步骤。

### codegen/generator.py
新增 `_fallback_for_error_file()` 方法，当 `file_info["status"] == "error"` 时：
1. 用正则表达式扫描源文件提取 `subroutine`/`function` 名称
2. 生成 `extern "C"` 前向声明（`.cpp` 中）
3. 填充 `file_info["units"]` 为虚构单元，使 `_generate_header()` 知道要声明哪些函数
4. 跳过正常的代码生成（`continue`）

同时新增 `_RE_FALLBACK_*` 正则常量（使用 `re.MULTILINE` 标志以支持多行匹配）。

## 测试

`tests/multi_fallback/`:
- `good.f` — 可转换的 Fortran 文件
- `bad.f` — 故意不可转换的文件（不平衡括号导致解析失败）
- `test_fallback.py` — 运行管道 → 验证 bad.h 包含 `extern "C"` 声明 → 编译包含 bad.h 的 C++ 文件

## 修改文件

- `src/steps/step3_parse.py` — 移除解析失败时的 `sys.exit(1)`
- `src/codegen/generator.py` — 新增 `_fallback_for_error_file()` 和正则常量
- `tests/multi_fallback/` — 新测试套件
