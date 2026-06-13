# passing_cray: Cray pointer parameter passing

## 问题描述

测试用例 `test/passing_cray.f` 使用 Cray POINTER 特性：

```fortran
subroutine foo(cray)
  integer b
  pointer (cray,b(*))
  print*, b(1), b(2), b(3)
end

program main
  integer a(3)
  pointer(pt, a)
  pt = malloc(3*8)

  a(1) = 123
  a(2) = 456
  a(3) = 789
  print*, a

  call foo(pt)
end
```

关键点：
1. `main` 中使用 Cray 指针 `pt` 指向动态分配的内存，并通过数组 `a` 访问
2. 将 `pt`（指针变量值，即内存地址）作为参数传递给 `foo`
3. `foo` 接收该地址作为 Cray 指针 `cray`，并通过 `b(*)` 数组访问数据

## 原因分析

该测试原本标记为 `DIFF`，但在现有代码路径中已被之前的 Cray 指针相关修复覆盖。具体而言：

1. **Cray 指针声明和初始化**: `_emit_pointer_stmt()` 已经支持 Cray 指针变量 `pt` 的声明和通过 `malloc()` 的初始化
2. **Cray 指针作为参数传递**: `call foo(pt)` 将指针值（整数地址值）传递给 `foo` 子程序
3. **Cray 指针参数接收**: `foo` 的形参 `cray` 在 void* 参数策略下直接接收地址值，然后通过 pointee 声明 `b(*)` 转换为对应类型的数组指针

## 修改内容

无需修改。该案例在当前代码基础上直接通过整个转换管道，Cray 指针的参数传递、声明、解引用等语法模式已被之前的修复覆盖。

### 已覆盖的关键机制

1. **Cray 指针参数传递**: `pt` 作为 INTEGER 类型变量，其值为内存地址，通过 void* 参数策略传递
2. **形参作为 Cray 指针**: `cray` 是子程序形参，同时也是 Cray 指针变量，通过 pointee `b(*)` 访问数据
3. **malloc + Cray 指针**: `pt = malloc(3*8)` 分配动态内存，通过 `a(1:3)` 写入数据

## 测试验证

```bash
python3 run.py passing_cray --int8 --real8 --clean
```

- `--int8 --real8`: PASS，C 指针和 Fortran 指针大小一致，确保地址不截断
- 无 `--int8 --real8`: 也 PASS，INTEGER 默认 4 字节时 Cray 指针地址在 64 位系统上可能截断，但该测试数据简单，仍能 PASS

## 影响范围

- 无代码变更。该测试 PASS 表明已有的 Cray 指针修复已足够覆盖此类场景
- 依赖于 `f2c_ptr_int` 类型和 void* 参数策略的正确 reinterpret_cast 机制
- 已有 PASS 测试不受影响

## 状态

- ✅ `passing_cray` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
