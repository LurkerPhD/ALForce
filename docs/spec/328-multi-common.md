# fix: multi_common — Multi-file COMMON block with cross-file subroutine calls

## 问题描述

`test/multi_common/` 是一个多文件测试用例，包含三个 `.f` 文件：
- `main.f` — 主程序，调用 `set_values()` 和 `show_values()`
- `set.f` — 定义 `set_values()`，设置 COMMON `/scr/` 中的变量
- `show.f` — 定义 `show_values()`，读取 COMMON `/scr/` 中的变量

三个文件通过 COMMON block `/scr/` 共享数据，但使用不同的成员名（`i, x` vs `n, val`）。

转换前的问题：代码生成器（`CppGenerator.generate()`）在处理每个文件时独立构建 `_known_subroutines`，导致 `main.f` 转换时无法识别 `set_values` 和 `show_values`（定义在别的文件中），生成的 C++ 代码中这两个调用被跳过，只输出了 `multi_common done`。

Diff 输出：
```
Fortran                        │ C++
─────────────────────────────────────────────────────────────────
✗ set: 42  3.14                │ ✗ multi_common done
✗  42  3.14                    │ ✗
✗ multi_common done            │ ✗
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `generate()` 方法中添加 **Phase 0**: 全局预扫描阶段，在处理每个文件之前，先扫描所有文件的全部程序单元，收集项目全局的子程序/函数名集合 `_global_subroutines`。

然后在每个文件的预扫描阶段，将 `_known_subroutines` 初始化为全局集合而非空集，确保跨文件子程序调用能被正确识别。

对于跨文件调用的子程序，在文件的前向声明区域补充对应的 `extern "C"` 前向声明，以便 C++ 编译器在编译时能找到符号声明。

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/codegen/generator.py` | 在 `generate()` 方法中添加全局预扫描阶段（Phase 0），初始化 `_known_subroutines` 为全局函数集；为跨文件调用的子程序补充前向声明 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean multi_common
  ...
  Phase 5: Compare   1    1    0    0    0    0.0s
  Overall            1    1    0    0    0    4.8s

$ python3 run.py --fc gfortran --int8 --real8 --clean multi_common
  ...
  Phase 5: Compare   1    1    0    0    0    0.0s
  Overall            1    1    0    0    0    4.7s
```

PASS — both ifort and gfortran output match.
