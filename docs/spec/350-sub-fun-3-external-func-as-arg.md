# sub_fun_3: External function passed as argument — already supported

## 问题描述

测试用例 `test/sub_fun_3.f` 是 DIFF 列表中的条目。Fortran 代码如下：

```fortran
      subroutine sub(f)
      print*, f(-333)
      end

      function fun(ix)
      fun = -ix
      end

      program prog
      external fun
      iix = -123
      call sub(fun)
      y = fun(iix)
      print*, iix, y 
      end
```

Fortran 允许将函数作为实际参数传递（通过 `external` 声明）。这里 `sub(fun)` 将函数 `fun` 作为参数传递给 `sub`，`sub` 在其内部调用形参 `f(-333)`。预期输出为：

```
333.000000000000     
                  -123   123.000000000000
```

## 现有支持

该案例**不需要任何代码修改**，现有 pipeline 已正确处理函数指针参数：

1. **调用处** (`prog` 主程序)：生成 `reinterpret_cast<void*>(F2C_ABI_PROC(fun))`，将函数地址转换为 `void*` 传递给 subroutine
2. **形参接收处** (`sub` subroutine)：`_p_f` 为 `void*`，通过 `reinterpret_cast<f2c_real (*)(void*)>(_p_f)(...)` 转换回函数指针并调用

生成的 C++ 代码：

```cpp
void F2C_ABI_PROC(sub)(void* _p_f) {
    f2c_integer _f2c_tmp_0 = (-333);
    f2c::write(6), reinterpret_cast<f2c_real (*)(void*)>(_p_f)(&_f2c_tmp_0);
}

extern "C" f2c_real fun_(void* _p_ix) {
    f2c_integer& ix = *static_cast<f2c_integer*>(_p_ix);
    f2c_real _result_val = {};
    _result_val = (-ix);
    return _result_val;
}

int main(int argc, char** argv) {
    // ...
    F2C_ABI_PROC(sub)(reinterpret_cast<void*>(F2C_ABI_PROC(fun)));
    // ...
}
```

## 测试结果

```bash
# ifort
$ python3 run.py --fc ifort --run diff sub_fun_3 --real8 --int8 --clean
  Phase 5 Compare: [1/1] PASS sub_fun_3

# gfortran
$ python3 run.py --fc gfortran --run diff sub_fun_3 --real8 --int8 --clean
  Phase 5 Compare: [1/1] PASS sub_fun_3
```

## 状态

- ✅ `sub_fun_3` — PASS（双编译器 ifort + gfortran）
