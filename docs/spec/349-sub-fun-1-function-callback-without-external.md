# fix: sub_fun_1 — Function callback without EXTERNAL declaration

## 问题描述

`test/sub_fun_1.f` 测试了将函数名作为参数传递给子例程（隐式回调）的模式：

```fortran
      subroutine sub(f)
            print*, f(-333)
      end

      function fun(ix)
      fun = -ix
      end

      program prog
      IIx = -123
      y = fun(IIx)
      call sub(fun)
      print*, IIx, y 
      end
```

预期输出：
```
   333.000000000000     
                  -123   123.000000000000     
```

生成的 C++ 中，`fun` 被当作隐式变量声明（`f2c_real fun = {0}`），而非函数名传递：

```cpp
// 生成的错误代码
f2c_real fun = {0};  // 不应存在
...
F2C_ABI_PROC(sub)(&fun);  // 错误：传递变量地址而非函数指针
```

## 根因分析

在 `codegen/generator.py` 的隐式变量声明循环中，所有在程序体中被引用的标识符（包括函数调用参数中的名称）都会被加入隐式声明。`call sub(fun)` 中的 `fun` 参数被 `_collect_stmt_names` 收集为隐式变量名，进而被声明为 `f2c_real fun = {0}`。

但实际上，`fun` 是同一文件中已定义的函数名（在 `_known_subroutines` 中有记录），应被视为函数引用而非变量。

## 相关已有实现

`_emit_call` 中已有对函数作为参数传递的处理（line 7805）：

```python
if arg_name in self._current_func_call_names and arg_name not in self._emitted_vars and arg_name not in self._local_var_types:
    mangled = self._abi_name(arg_name)
    arg_strs.append(f"reinterpret_cast<void*>({mangled})")
    continue
```

但该条件因 `fun` 已被声明为隐式变量（加入 `_emitted_vars` 和 `_local_var_types`）而失效。

## 修改方案

在 `codegen/generator.py` 的三个隐式变量声明位置添加跳过已知函数/子例程名的检查：

### 修改 1：`_emit_program`（line ~3963）

```python
# 修改前
for vname in sorted(implicit):
    vlow = vname.lower()
    if vlow in self._do_vars or vlow in equiv_names or vlow in common_names:
        continue
    if vlow in self._emitted_vars or vlow in declared:
        continue
    ctype = self._get_implicit_type(prog, vname)

# 修改后
for vname in sorted(implicit):
    vlow = vname.lower()
    if vlow in self._do_vars or vlow in equiv_names or vlow in common_names:
        continue
    if vlow in self._emitted_vars or vlow in declared:
        continue
    # Skip names that are known subroutines/functions in the file
    # (they are function references, not local variables)
    if vlow.upper() in self._known_subroutines:
        continue
    ctype = self._get_implicit_type(prog, vname)
```

### 修改 2：`_emit_subroutine`（line ~5043）

相同逻辑添加到子例程的隐式变量声明循环。

### 修改 3：`_emit_function`（line ~5823）

相同逻辑添加到函数的隐式变量声明循环。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 在 `_emit_program`、`_emit_subroutine`、`_emit_function` 三处隐式变量声明循环中添加 `_known_subroutines` 跳过检查 |

## 测试结果

```
python3 run.py --fc ifort --cc g++ sub_fun_1 --clean --int8 --real8 --compare-mode live
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS sub_fun_1
```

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
    f2c_integer iix = {0};
    f2c_real y = {0};
    iix = (-123);
    f2c_integer _f2c_tmp_0 = iix;
    y = F2C_ABI_PROC(fun)(&_f2c_tmp_0);
    F2C_ABI_PROC(sub)(reinterpret_cast<void*>(F2C_ABI_PROC(fun)));
    f2c::write(6), iix, y;
    return 0;
}
```

回归测试：
- `external_arg_simple` — PASS
- `external_arg_function` — PASS
- `external_arg_pass_call` — PASS
- `external_arg_layers` — PASS
- `external_arg_subroutine` — PASS
- `implied_external_arg_sub` — PASS
- `sub_fun_1` — PASS
