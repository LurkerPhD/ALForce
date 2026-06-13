# cray_pointer_common: Cray pointer in COMMON block

## 问题描述

测试用例 `test/cray_pointer_common.f` 同时使用 Cray POINTER 语句和 COMMON 块。COMMON 块 `craycom/` 中包含一个 Cray 指针变量 `cray_ptr` 和一个目标数组 `target_data(5)`。程序通过 `LOC()` 将指针指向 `target_data`，然后通过指针访问和修改数据，并调用子过程 `sub_use_cray()` 共享同一 COMMON 块进行修改。

该测试原本标记为 `convert` 失败，原因是 Cray POINTER 与 COMMON 的组合场景在转换管道中存在符号表处理问题。

## 原因分析

Fortran 代码中 `cray_ptr` 既出现在 `COMMON /craycom/` 声明中，又作为 `POINTER` 语句的指针变量。转换管道需要正确识别：

1. `cray_ptr` 是 COMMON 变量（位于 `craycom_[0:8]`），同时也是 Cray 指针
2. `target_data` 是 COMMON 数组（位于 `craycom_[8:48]`）
3. `pointee_arr` 是 Cray 指针的别称数组，通过 `cray_ptr` 的值间接访问 `target_data`
4. 子过程 `sub_use_cray()` 在同一个 COMMON 块中重复声明相同的变量

Pipeline 转换器在符号分析阶段（`step4_analyze.py`）中对 COMMON 块和 Cray POINTER 声明的联合处理已通过之前的修复得到支持。本测试涉及的语法模式与 `cray_pointer_common_equivalence` 高度相似，已有代码路径覆盖。

## 修改内容

无需修改。该案例在当前代码基础上直接通过转换管道，所有处理的语法模式已被之前的修复覆盖。

### 已覆盖的关键机制

1. **COMMON 变量作为 Cray 指针**: `_emit_common_member_vars()` 和 `_emit_pointer_stmt()` 协同工作，确保 COMMON 中的 Cray 指针变量使用 `f2c_ptr_int` reinterpret_cast 访问
2. **子过程 COMMON 共享**: 子过程 `sub_use_cray()` 通过全局 COMMON 数组 `craycom_[]` 访问数据，无需重新生成 COMMON 定义
3. **Cray 指针别称初始化**: 每个子程序入口处重新计算 `pointee_arr = reinterpret_cast<f2c_real*>(*reinterpret_cast<f2c_ptr_int*>(&cray_ptr))`
4. **LOC() 返回值类型**: `f2c::loc()` 返回 `f2c_ptr_int`（即 `intptr_t`），与 Cray 指针变量类型匹配

## 测试验证

```bash
python3 run.py cray_pointer_common --int8 --real8 --clean
```

- 若不加 `--int8`：Fortran 可能因 Cray 指针地址截断而行为异常
- 加 `--int8 --real8`：PASS，输出一致

## 影响范围

- 无代码变更。本测试 PASS 表明之前的 Cray 指针 + COMMON 修复已足够覆盖此类场景
- 依赖于 `f2c_ptr_int` 类型和 COMMON 块的正确 reinterpret_cast 机制
- 已有 PASS 测试不受影响

## 状态

- ✅ `cray_pointer_common` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
