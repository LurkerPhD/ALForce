# `external_arg_pass_call.f` 外部子例程参数链式传递并调用

## 问题描述

`test/external_arg_pass_call.f` 测试了外部子例程参数在多层子例程间传递并在最终层调用的场景：

```fortran
program prog
  external ext_impl
  call sub(ext_impl)
end

subroutine sub(ext)
  external ext
  call sub2(ext)      ! ← ext 作为参数转发
  call ext(3)         ! ← ext 被直接调用（回调）
end

subroutine sub2(ext)
  external ext
  call ext(4)         ! ← ext 被直接调用（回调）
end

subroutine ext_impl(num)
  write(6, *) num
end
```

## 已修复状态

该案例的 C++ 生成和运行均正确通过，依赖的修复已在以下 spec 中完成：

- `docs/spec/79-external-arg-non-const.md` — EXTERNAL 声明解析、`Call` 类型检测、链式传递转发
- `docs/spec/78-external-arg-function.md` — 外部函数参数的回调调用、函数指针传参
- `docs/spec/100-external-arg-layers.md` — EXTERNAL 声明识别参数、子例程回调返回类型修正、临时变量声明发出

生成的 C++ 代码正确地将 `ext_impl` 作为函数指针传递，并在 `sub`/`sub2` 中通过 `void*` 函数指针回调：

```cpp
// PROGRAM prog
int main(int argc, char** argv) {
    F2C_ABI_PROC(sub)(reinterpret_cast<void*>(F2C_ABI_PROC(ext_impl)));
    return 0;
}

void F2C_ABI_PROC(sub)(void* _p_ext) {
    F2C_ABI_PROC(sub2)(_p_ext);                    // 转发 void*
    f2c_integer _f2c_tmp_0 = 3;
    reinterpret_cast<void (*)(void*)>(_p_ext)(&_f2c_tmp_0);  // 回调
}

void F2C_ABI_PROC(sub2)(void* _p_ext) {
    f2c_integer _f2c_tmp_0 = 4;
    reinterpret_cast<void (*)(void*)>(_p_ext)(&_f2c_tmp_0);  // 回调
}
```

## 涉及文件

无代码修改 — 该案例的修复已由上述三个外部参数相关 spec 覆盖。

## 影响

- ✅ `external_arg_pass_call` — 从 C++编译失败转为 PASS
- 回归测试通过
