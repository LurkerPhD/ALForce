# 验证 `external_arg_subroutine` — 外部子例程参数传递（子例程引用）

## 问题描述

`test/external_arg_subroutine.f` 测试了外部子例程作为参数传递的场景：

```fortran
subroutine sub1(num)
  write(6, *) num
  return
end

subroutine sub2(subr)
  implicit none
  external subr
  call subr(2)
  return
end

program prog
  implicit none
  external sub1
  call sub1(1)
  call sub2(sub1)
end
```

预期输出：
```
 1
 2
```

关键测试点：
1. **主程序调用 `sub1`** — 直接调用带整型参数的子例程
2. **主程序将 `sub1` 传递给 `sub2`** — 子例程引用作为参数传递
3. **`sub2` 通过外部参数调用回调** — 通过 `void*` 接收函数指针，再转换为 `void (*)(void*)` 调用

## 根因分析

该案例与 `external_arg_layers`（见 `100-external-arg-layers.md`）和 `external_arg_simple`（见 `225-external-arg-simple.md`）属于同一类问题。代码生成器 `codegen/generator.py` 中对外部函数参数的检测和处理在 #100 中已修复：

1. **EXTERNAL 声明用于参数检测** — 扫描 `Declaration` 节点的 `var_type == "EXTERNAL"`，将参数名加入 `external_param_names`
2. **子例程回调的返回类型** — 通过 `Call` 节点调用时返回类型固定为 `void`
3. **临时变量声明** — `_emit_call()` 和 `_emit_function_call()` 中正确发出临时变量声明

## 验证结果

```
external_arg_subroutine ... PASS
```

生成的 C++ 代码正确：

```cpp
void F2C_ABI_PROC(sub1)(void* _p_num) {
    f2c_integer& num = *static_cast<f2c_integer*>(_p_num);
    f2c::write(6), num;
    return;
}

void F2C_ABI_PROC(sub2)(void* _p_subr) {
    f2c_integer _f2c_tmp_0 = 2;
    reinterpret_cast<void (*)(void*)>(_p_subr)(&_f2c_tmp_0);
    return;
}

int main(int argc, char** argv) {
    {
        f2c_integer _f2c_arg_1 = 1;
        F2C_ABI_PROC(sub1)(&_f2c_arg_1);
    }
    F2C_ABI_PROC(sub2)(reinterpret_cast<void*>(F2C_ABI_PROC(sub1)));
    return 0;
}
```

## 结论

`external_arg_subroutine` 无需额外修改即可 PASS。代码生成器对外部函数参数的支持完整覆盖了：
- 子例程引用作为函数指针传递（`reinterpret_cast<void*>(F2C_ABI_PROC(...))`）
- 外部子例程参数通过 `void*` 接收并转换为 `void (*)(void*)` 回调
- 包含多个子例程和主程序的完整调用链

此案例作为 #100 修复的回归验证。
