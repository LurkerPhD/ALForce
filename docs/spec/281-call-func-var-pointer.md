# fix: call_func_var_pointer — Cray 指针作为子程序参数传递时 pointee 初始化

## 问题描述

`test/call_func_var_pointer.f` 中，Cray 指针变量 `p` 作为参数传递给子程序 `modify_ptr`。子程序内通过 `pointer(p_in, tar_local)` 声明了指针-目标对，但转换后的 C++ 代码未将 `tar_local` 与 `p_in` 中已有的地址值关联：

```fortran
program main
    implicit none
    integer tar
    pointer(p, tar)

    integer my_var
    data my_var / 0 /

    p = loc(my_var)
    call modify_ptr(p)
    print *, tar
end

subroutine modify_ptr(p_in)
    implicit none

    integer tar_local
    pointer (p_in, tar_local)

    tar_local = 999
end
```

转换后生成的 C++ 代码中：
```cpp
f2c_ptr_int& p_in = *static_cast<f2c_ptr_int*>(_p_p_in);
f2c_integer* tar_local = nullptr;    // ← 未初始化！
*tar_local = 999;                    // ← 空指针解引用 → 段错误
```

`tar_local` 被初始化为 `nullptr`，但 `p_in` 作为参数已持有调用者传入的有效地址。写入 `*tar_local` 导致运行时段错误（空输出）。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_pointer_stmt` 方法中，当 Cray 指针变量已在当前作用域有定义时（例如作为子程序参数传入），立即将 pointee 初始化为指针所持有的地址：

```python
# If the pointer is already defined (e.g. subroutine parameter), initialize
# pointee from the pointer's current value immediately.
elif ptr_name in self._local_var_types and ptr_name not in self._emitted_vars:
    self._emit(f"{_safe_ident(pointee_name)} = reinterpret_cast<{pointee_type}*>({_safe_ident(ptr_name)});")
```

修复前：
```cpp
f2c_integer* tar_local = nullptr;
*tar_local = 999;  // 段错误
```

修复后：
```cpp
f2c_integer* tar_local = nullptr;
tar_local = reinterpret_cast<f2c_integer*>(p_in);  // 从 p_in 获取有效地址
*tar_local = 999;  // 正确写入 my_var
```

关键判断条件：
- `ptr_name in self._local_var_types`：指针已在之前声明（通过参数 cast 或其他声明）
- `ptr_name not in self._emitted_vars`：指针非由本 PointerStmt 首次声明（避免本地变量场景下的重复初始化）

对于本地变量 Cray 指针（如主程序中的 `pointer(p, tar)`），`ptr_name` 不在 `_local_var_types` 中，保持原有 `nullptr` 初始化行为，等到 `p = loc(my_var)` 赋值语句时才由 `_emit_assignment` 中的 pointee 更新机制完成关联。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_emit_pointer_stmt` 增加 `elif` 分支：当 Cray 指针已定义（子程序参数）时立即初始化 pointee |
| `PROGRESS.md` | `call_func_var_pointer` 从 `⚠ 输出不一致` 移至 `✅ 已完成`，更新统计表 |
| `docs/spec/281-call-func-var-pointer.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean call_func_var_pointer
Phase 5: Compare ... PASS call_func_var_pointer
```

同时验证了已有 PASS 测试未受影响：
```
$ python3 run.py --fc ifort --int8 --real8 --clean add_reals array_ops
Phase 5: Compare ... PASS add_reals PASS array_ops

$ python3 run.py --fc ifort --int8 --real8 --clean cray_pointer{1..6} cray_pointer_basic passing_cray pointee_character pointee_undeclared
Phase 5: Compare ... 10/10 PASS
```
