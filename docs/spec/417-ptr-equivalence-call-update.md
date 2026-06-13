# fix: EQUIVALENCE base Cray pointer update after subroutine call — 417

## 问题描述

当用 EQUIVALENCE 把 Cray pointer 变量（如 `ptr`）别名为一个数组元素（如 `ptrs(1)`），
然后调用子程序时传入数组（`call sp(ptrs)`），生成的 C++ 代码不会更新 pointee 变量。

**Fortran 源码（`test/point_chage.f`）**：
```fortran
INTEGER ptrs(2)
pointer (ptr, a(50))
pointer (ptr, b(50))
pointer (ptr1, c(50))
pointer (ptr1, d(50))
EQUIVALENCE(ptrs(1),ptr)
EQUIVALENCE(ptrs(2),ptr1)
data ptrs / -1 /

print *, '修改ptrs后：', loc(a)
call sp(ptrs)    ! ptrs 被传入子程序，sp 内部修改了 ptrs(1) 的值
print *, '修改ptrs后：', loc(a)  ! 期望 loc(a) 反映 ptrs(1) 的新值
```

**生成的 C++（修复前）**：
```cpp
a = reinterpret_cast<f2c_real*>(ptr);   // a 从 ptr (=ptrs[0]) 取值
F2C_ABI_PROC(sp)(&ptrs);                // sp 写入 1234.0 (REAL) 到 &ptrs
// 缺少: a 的重新计算 ← ptr (=ptrs[0]) 已被修改
f2c::write(6), "修改ptrs后：", f2c::loc(a);  // a 仍指向旧地址
```

**DIFF 输出**：
```
Fortran                        │ C++
修改ptrs后：   4653142004841054208 │ 修改ptrs后：                    -1
```

调用 `call sp(ptrs)` 后，`ptrs(1)` 被写入 1234.0 的位模式（4653142004841054208），
但 C++ 端的 pointee 变量 `a` 未重新从 `ptr` 读取，导致输出仍为初始值 -1。

## 修改方案

在 `codegen/generator.py` 的 `_emit_call` 方法中，已有逻辑会在子程序调用后
更新 Cray pointer 参数对应的 pointee。但仅当参数名**直接**是 Cray pointer 变量名时触发。
当参数是 EQUIVALENCE 基数组（如 `ptrs`），其元素别名了 Cray pointer 变量，则需要额外检查。

**处理流程**：
1. 遍历子程序调用的参数
2. 若参数名在 `_equiv_cray_ptr_reverse` 映射中（即该参数是 EQUIVALENCE base）
3. 对每个别名 Cray pointer，刷新对应的 pointee 变量

### 关键代码修改

```python
# After a subroutine call, also update pointees when the argument
# is an EQUIVALENCE base that aliases Cray pointer variables
if hasattr(self, '_equiv_cray_ptr_reverse'):
    for a in args:
        if isinstance(a, dict) and a.get("__type__") == "Identifier":
            aname = a.get("name", "").lower()
            if aname in self._equiv_cray_ptr_reverse:
                for alias_name in self._equiv_cray_ptr_reverse[aname]:
                    if alias_name not in updated_ptrs:
                        for pn, pv in self._pointee_map.items():
                            if pv == alias_name:
                                pt = self._local_var_types.get(pn, "f2c_integer")
                                self._emit(f"{pn} = reinterpret_cast<{pt}*>({alias_name});")
```

**修复后生成的 C++**：
```cpp
F2C_ABI_PROC(sp)(&ptrs);
a = reinterpret_cast<f2c_real*>(ptr);   // ← 新增：重新计算 a
b = reinterpret_cast<f2c_real*>(ptr);
c = reinterpret_cast<f2c_real*>(ptr1);
d = reinterpret_cast<f2c_real*>(ptr1);
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在 `_emit_call` 中增加 EQUIVALENCE base 别名 Cray pointer 时的 pointee 刷新逻辑 |

## 测试结果

```bash
$ python3 run.py --int8 --real8 --clean point_chage
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] point_chage ... ✓
Phase 2: CMake configure ...
  ✓ Configure done
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_point_chage_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS point_chage
```

**PASS** — C++ 输出与 ifort Fortran 输出完全一致。
