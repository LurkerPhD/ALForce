# ENTRY 语句与交替返回综合案例

## 概述

支持同时包含 `ENTRY` 语句和交替返回参数（alternate return）的 Fortran 子程序，确保 `entry foo2` 作为别名入口正确生成包装函数，`call BULKGT(*100, i)` 的交替返回调用正确转换为带 `goto` 标签的 C++ 代码。

## 问题描述

`test/entry_and_stmt.f` 包含三个核心特性组合：

1. **交替返回子程序**：`SUBROUTINE BULKGT(*, p1)` 中 `*` 表示交替返回参数，`return 1` 触发跳回调用者的标签
2. **无参数 ENTRY**：`entry foo2` 作为 `foo1` 的别名入口
3. **交替返回调用**：`call BULKGT(*100, i)` 中 `*100` 是标签 `100` 的交替返回目标

## 转换结果

生成的 C++ 代码正确实现了上述语义：

```cpp
// BULKGT: 交替返回通过额外 int* 参数实现
void BULKGT(int* _ret_label_1, void* _p_p1) {
    f2c_integer& p1 = *static_cast<f2c_integer*>(_p_p1);
    if (f2c_logical(f2c::abs(p1) < 3)) {
        *_ret_label_1 = 1;
        return;
    }
    return;
}

// foo1: 调用 BULKGT 并处理交替返回
void FOO1() {
    f2c_integer i = {0};
    i = 0;
    label_100:
    f2c::write(6), "i value:", i;
    i = (i + 1);
    {
        int _alt_ret_0_0 = 0;
        BULKGT(&_alt_ret_0_0, &i);
        if (_alt_ret_0_0) goto label_100;
    }
}

// foo2: ENTRY 别名，直接调用 foo1
void FOO2() {
    FOO1();
}

int main(int argc, char** argv) {
    FOO1();
    FOO2();
    return 0;
}
```

## 关键实现

- `codegen/generator.py`：`_emit_alternate_return_call_aux()` 为交替返回调用生成临时 int 变量 + `goto`；`_emit_subroutine_entry()` 为无参数 ENTRY 生成别名包装函数
- `parser/parser.py`：`parse_call()` 识别 `CALL name(*label, args)` 语法
- `semantic/analyzer.py`：注册 ENTRY 名称为可调用符号

## 测试案例

- `test/entry_and_stmt.f`：ENTRY + 交替返回综合测试
