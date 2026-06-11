# f90_pointer_deallocate: Fortran pointer DEALLOCATE + NULLIFY

## 问题描述

`test/f90_pointer_deallocate.f` 测试 Fortran 指针的 `DEALLOCATE` 和 `NULLIFY` 操作。Fortran 中，`real, pointer :: p(:)` 声明一个指针数组，`allocate(p(4))` 分配内存，`deallocate(p)` 释放，`nullify(p)` 将指针置空，`associated(p)` 随后返回 `.false.`。

之前该案例标记为 C++ 编译失败，但实际上代码生成和编译均已正确。

## 修复方法

无需修复 — 代码生成器已经正确处理了以下模式：

1. `real, pointer :: p(:)` → `std::vector<f2c_real> p;` — 在 `ast_nodes.py` 中，POINTER 属性的数组类型映射为 `std::vector`
2. `allocate(p(4))` → `p.resize(4);` — allocate 转为 vector 的 resize
3. `deallocate(p)` → `p.clear(); p.shrink_to_fit();` — 释放内存
4. `nullify(p)` → 在 C++ 中已是空 vector，无需额外操作
5. `associated(p)` → `f2c::associated(p)` — runtime 中 `f2c::associated` 对空 vector 返回 `false`

## 涉及文件

- `deepf2c/codegen/generator.py` — 已有对 pointer/allocatable 向量的正确处理
- `deepf2c/runtime/` — 已有 `f2c::associated()` 实现

## 测试结果

```
Phase 5: Run & compare (1 tests)
    [1/1] PASS f90_pointer_deallocate
```

## 影响

- PROGRESS.md: `❌ C++编译失败` 减少 1 → 74；`✅ 已完成 (PASS)` 增加 1 → 265
