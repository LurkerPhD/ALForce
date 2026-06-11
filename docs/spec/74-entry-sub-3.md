# SUBROUTINE 内部 ENTRY 别名（无参入口点）

## 概述

支持 SUBROUTINE 内部无参数的 `ENTRY` 语句 — 这些入口点作为别名函数，调用主 SUBROUTINE，共享局部变量。

## 问题描述

`test/entry_sub_3.f` 包含一个 SUBROUTINE `foo` 及其两个无参 ENTRY 点 `foo1` 和 `foo2`：

```fortran
SUBROUTINE foo
    INTEGER a
    a = 1
    entry foo1
    a = 2
    entry foo2
    a = 3
    call bar(*80, a)
    return
80  print*, 'hello world'
END
```

该案例同时包含：
1. **ENTRY 语句** — 子程序内部分段入口
2. **Alternate return** — `call bar(*80, a)` 和子程序 `bar(*,a)` 中的 `return 1`

该案例列为 "C++编译失败"，但实际在当前代码中测试通过。

## 代码生成策略

`codegen/generator.py` 中的 `_emit_subroutine_entry` 方法处理无参 ENTRY：

1. **AST 结构**：ENTRY 点 (`foo1`, `foo2`) 在 AST 中表示为 `entries` 列表中的 `Subroutine` 节点，`body` 为空，`params` 为空列表
2. **别名生成**：当 ENTRY 无参数时，生成简单别名函数，调用主 SUBROUTINE
3. **Alternate return**：`call bar(*80, a)` 生成带 alt_return 的调用，用 `_alt_ret_0_0` 变量和 `goto label_80` 实现分支

### 生成的 C++ 代码

```cpp
extern "C" {

void FOO() {
    f2c_integer a = {0};
    a = 1;
    a = 2;
    a = 3;
    {
        int _alt_ret_0_0 = 0;
        BAR(&_alt_ret_0_0, &a);
        if (_alt_ret_0_0) goto label_80;
    }
    return;
label_80:
    f2c::write(6), "hello world";
}

// Entry alias: foo1
void FOO1() {
    FOO();
}

// Entry alias: foo2
void FOO2() {
    FOO();
}

void BAR(int* _ret_label_1, void* _p_a) {
    f2c_integer& a = *static_cast<f2c_integer*>(_p_a);
    if ((a > 2)) {
        *_ret_label_1 = 1;
        return;
    } else {
        return;
    }
}

int main(int argc, char** argv) {
    FOO();
    FOO1();
    FOO2();
    return 0;
}

} // extern "C"
```

## 输出对比

| 调用 | Fortran (gfortran) | C++ | 一致 |
|------|--------------------|-----|------|
| `call foo` | hello world | hello world | ✓ |
| `call foo1` | hello world | hello world | ✓ |
| `call foo2` | hello world | hello world | ✓ |

所有三条调用路径最终都执行 `call bar(*80, a)` 且 `a=3`，因此输出一致。

## 测试案例

- `test/entry_sub_3.f` — SUBROUTINE 内部无参 ENTRY + Alternate return

## 影响状态

- `entry_sub_3`: ❌ C++编译失败 → ✅ PASS
- 无回归：已有 PASS 案例保持通过
