# entry_equiv: 修复 ENTRY 函数中 EQUIVALENCE 别名缺失问题

## 问题描述

`tests/entry_equiv.f` 测试案例在 Fortran 中输出正确结果 (BAR: 42)，但生成的
C++ 代码输出错误 (BAR: 0)。原因是 ENTRY 函数 `bar()` 未能发出父程序 `foo()`
中通过 EQUIVALENCE 声明的别名引用。

## 根因

`_emit_subroutine_entry` 方法在生成 ENTRY 函数的函数体时，会发出：
1. 父程序的局部变量声明
2. COMMON 变量引用
3. 文件级共享局部变量的引用别名
4. 隐式变量声明

但从未发出 EQUIVALENCE 别名引用 (`f2c_integer& ival = karr(2);`)。

结果是 `bar()` 将 `IVAL` 作为零初始化的局部变量发出，而不是指向 COMMON 数组
元素的引用别名，导致输出 0 而非 42。

## 修复

在 `_emit_subroutine_entry` 的两个代码路径（无参数路径和有参数路径）中：

1. 在发出父部署声明**前**调用 `_collect_equivalence_info(parent_body, ...)` 
   收集 EQUIVALENCE 信息
2. 从 `parent_decls`（防止重复声明 `f2c_integer ival = {0};`）和 skip_names 
   中排除 EQUIVALENCE 变量名
3. 在 COMMON 引用之后调用 `_emit_equivalence_refs(equiv_map, parent, ...)`
   发出 EQUIVALENCE 别名引用 (`f2c_integer& ival = karr(2);`)
4. 将 EQUIVALENCE 别名变量名加入 `_emitted_vars`，使其不会作为隐式变量被再次声明

## 文件变更

- `src/codegen/generator.py`: `_emit_subroutine_entry` 方法的两条路径中增加
  EQUIVALENCE 别名引用的收集与发出
- `todo.md`: entry_equiv 标记为已完成，DIFF 计数减 1，PASS 计数加 1
