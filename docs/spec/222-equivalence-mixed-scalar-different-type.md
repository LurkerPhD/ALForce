# equivalence_mixed: 不同类型标量 EQUIVALENCE 测试 PASS

## 问题描述

`test/equivalence_mixed.f` 测试不同类型（INTEGER 与 REAL）标量通过 `EQUIVALENCE` 共享内存的场景：

```fortran
program prog
      equivalence(num, val)
      val = 1.2
      write(6, '(f3.1)') val
      num = 0
      if (val .eq. 1.2) stop 'equivalence failure'
      end
```

流程：`val = 1.2` 写入 REAL → 以 `(f3.1)` 格式输出 → `num = 0` 写入 INTEGER 覆盖相同内存 → 检查 `val` 是否仍等于 1.2（若是则说明 EQUIVALENCE 未生效）。

## 分析

此测试属于"不同类型标量 EQUIVALENCE"场景，此前已在 `deepf2c/codegen/generator.py` 的 `_emit_equivalence_refs()` 中得到支持：

- 当基变量是局部标量（非 COMMON，无维度）时，使用 `reinterpret_cast` 生成类型别名引用
- 这适用于 `equivalence_mixed`（INTEGER ↔ REAL 共享相同 8 字节存储）

## 生成的 C++ 代码

```cpp
f2c_integer num = {0};
f2c_real& val = *reinterpret_cast<f2c_real*>(&num);
val = 1.2;
f2c::write(6, "(f3.1)"), val;
num = 0;
if (f2c_logical(val == 1.2)) {
    fprintf(stderr, "equivalence failure\n");
    exit(0);
}
```

使用 `reinterpret_cast<f2c_real*>(&num)` 确保 `val` 和 `num` 共享同一段内存，写入 `num` 会改变 `val` 的位模式。

## 影响范围

- 不影响其他已有 PASS 测试
- 此修复已在 `complex_bug`（spec 206）和 `data_byte`（spec 100）的 EQUIVALENCE 类型别名处理中涵盖

## 状态

- ✅ `equivalence_mixed` — PASS（ifort + g++）
