# write_name: WRITE as variable name shadowing Fortran keyword

## 问题描述

测试用例 `test/write_name.f` 使用 `WRITE` 作为变量名（通过 `IMPLICIT INTEGER (A-Z)` 隐式声明），与 Fortran 内置 `WRITE` 语句关键字冲突。Fortran 代码如下：

```fortran
PROGRAM write_example
    IMPLICIT INTEGER (A-Z)
    DATA    WRITE  /4/

    TEST = 8

    write(6,*) WRITE
    write(6,*) TEST

END PROGRAM write_example
```

其中 `WRITE(6,*) WRITE` 的第一个 `WRITE` 是 Fortran 内置输出语句，第二个 `WRITE` 是整型变量名。

## 处理策略

该案例无需任何代码修改即可 PASS，原因如下：

1. **解析器上下文区分**：Parser 能够通过语法上下文区分 `WRITE` 关键字和 `WRITE` 变量引用——`WRITE(6,*)` 结构中的第一个 `WRITE` 被识别为 I/O 语句关键字，后续的 `WRITE` 被识别为变量引用。

2. **safe_ident 不转义 WRITE**：`_safe_ident()` 仅转义 C++ 保留关键字（如 `and` → `and_`），而 `write` 不是 C++ 保留字，因此变量名保持为 `write`。

3. **IMPLICIT 隐式声明**：`IMPLICIT INTEGER (A-Z)` 使所有未显式声明的变量默认为整型，解析器正确为其生成类型声明。

## 生成代码效果

```cpp
// 生成的 C++ 代码
f2c_integer test = {0};
static f2c::data_var<f2c_integer> write = 4;

test = 8;
f2c::write(6), write;
f2c::write(6), test;
```

## 影响范围

- 仅影响 `WRITE` 作为变量名的测试用例
- 不影响其他已有 PASS 测试
- 无需修改 runtime 或 pipeline 代码

## 状态

- ✅ `write_name` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
