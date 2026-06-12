# 验证 `external_arg_simple` — 简单外部子例程参数传递

## 问题描述

`test/external_arg_simple.f` 测试了简单的外部子例程参数传递：
- 主程序 `prog` 声明 `show1` 和 `show2` 为 `external`
- `show` 子例程接收 `which` 参数（声明为 `external`），并通过 `call which(i)` 调用
- `show1` 和 `show2` 分别打印 `10+i` 和 `20+i`

预期输出：
```
13
24
```

## 根因分析

该案例与 `external_arg_layers`（见 `100-external-arg-layers.md`）属于同一类问题。代码生成器 `codegen/generator.py` 中对外部函数参数的检测和处理在 #100 中已修复：

1. **EXTERNAL 声明用于参数检测** — 扫描 `Declaration` 节点的 `var_type == "EXTERNAL"`，将参数名加入 `external_param_names`
2. **子例程回调的返回类型** — 通过 `Call` 节点调用时返回类型固定为 `void`
3. **临时变量声明** — `_emit_call()` 和 `_emit_function_call()` 中正确发出临时变量声明

## 验证结果

```
external_arg_simple ... PASS
```

生成的 C++ 代码正确：

```cpp
void F2C_ABI_PROC(show)(void* _p_which, void* _p_i) {
    f2c_integer& i = *static_cast<f2c_integer*>(_p_i);
    f2c_integer _f2c_tmp_0 = i;
    reinterpret_cast<void (*)(void*)>(_p_which)(&_f2c_tmp_0);
}

int main(int argc, char** argv) {
    {
        f2c_integer _f2c_arg_1 = 3;
        F2C_ABI_PROC(show)(reinterpret_cast<void*>(F2C_ABI_PROC(show1)), &_f2c_arg_1);
    }
    {
        f2c_integer _f2c_arg_2 = 4;
        F2C_ABI_PROC(show)(reinterpret_cast<void*>(F2C_ABI_PROC(show2)), &_f2c_arg_2);
    }
    return 0;
}
```

## 结论

`external_arg_simple` 无需额外修改即可 PASS。代码生成器对外部函数参数的支持覆盖了直接的子例程引用传递场景。此案例作为 #100 修复的回归验证。
