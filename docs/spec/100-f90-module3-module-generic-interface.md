# fix: f90_module3 — F90 module with generic interface and DATA

## 问题描述

`test/f90_module3.f90` 包含一个模块 `my_module`，其中：
- `DATA cnt /0/` 初始化公共变量
- `INTERFACE adder` 泛型接口，包含 `addint`/`addreal`/`adddouble` 三个模块过程
- 模块内含多个 `CONTAINS` 子程序，使用模块变量 `cnt`

测试失败：
1. **Preprocessor 格式检测错误**：`complex(kind=8), intent(inout) :: a, b` 中的 `complex(` 开头的行被 `_is_fixed_format` 误判为固定格式的注解标记（`c` in column 1），导致 `.f90` 文件被当作固定格式处理，预处理输出全部损坏。
2. **`write_one_default` 未处理 `data_var<T>`**：模块变量 `cnt` 的类型为 `f2c::data_var<f2c_integer>`，通过隐式转换传入 `write_builder::operator,` 时模板推导为 `data_var<f2c_integer>`，绕过了 `f2c_integer` 专用的格式化分支，导致整数输出缺少前导空格。
3. **整数格式化宽度不匹配 ifort**：list-directed 输出中 8 字节整数的格式为 `"%21ld"`（21 字符），但 ifort 使用 22 字符宽度。
4. **复数 literal 类型不匹配目标变量**：`da = (973.322, 0.0)` 的 literal 被生成为 `f2c_complex{...}`（单精度）而非 `f2c_dcomplex{...}`（双精度），导致浮点数精度损失。

## 修改方案

### 1. 修复格式检测（`step2_preproc.py`）

`_is_fixed_format()` 在检查 `.f90` 文件时，从第一个 token 提取纯字母前缀（alphabetic stem）后再比对 `_C_KEYWORDS` 集合。例如 `complex(kind=8),` 的首个 token 会被提取为 `COMPLEX`，正确识别为 Fortran 关键字而非固定格式注解。

### 2. 修复 `data_var<T>` I/O（`runtime/write.h`）

在 `write_builder` 中新增 `operator,(const f2c::data_var<T>&)` 重载，将 `data_var<T>` 解包为 `T&` 后再转发到常规的 `operator,`，确保类型匹配正确的格式化分支。

### 3. 修复整数格式化宽度（`runtime/write.h`）

将 list-directed 整数格式从 `"%21ld"` 改为 `" %21ld"`（添加前导空格），使得 8 字节整数的输出宽度为 22 字符，与 ifort 一致。

### 4. 修复复数 literal 类型推断（`codegen/generator.py`）

在 `_emit_assignment()` 中，当赋值的目标变量类型为 `f2c_dcomplex` 且右值为 `COMPLEX` literal 时，将 literal 类型从 `f2c_complex` 修正为 `f2c_dcomplex`。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/steps/step2_preproc.py` | `_is_fixed_format()` 中提取首个 token 的纯字母前缀再比对关键字 |
| `deepf2c/runtime/write.h` | 新增 `data_var<T>` 的 `operator,` 重载；修正 list-directed 整数格式为 `" %21ld"` |
| `deepf2c/codegen/generator.py` | 复数 literal 赋值时匹配目标变量类型 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean f90_module3
Phase 4: Run & compare (1 tests)
    [1/1] PASS f90_module3
```

回归测试：12 个复数相关算例与 5 个模块相关算例全部 PASS，无退化。
