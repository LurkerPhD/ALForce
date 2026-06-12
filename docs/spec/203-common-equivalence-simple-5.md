# common_equivalence_simple_5: COMMON + EQUIVALENCE 多重别名链输出一致

## 问题描述

`test/common_equivalence_simple_5.f` 包含一个 COMMON 块 `/all/` 中的数组 `n1(2)`、`n2(2,3)` 与多个局部数组之间的 EQUIVALENCE 别名链。

```fortran
program prog
  common /all/ n1(2), n2(2,3)
  dimension m1(8)
  equivalence (m1, n1)
  dimension m1a(2)
  equivalence (m1a, n1(1))
  dimension m1b(2)
  equivalence (m1b(1), n1)
  dimension m1c(2)
  equivalence (m1c(1), n1(1))
  dimension m2(6)
  equivalence (m2, n2)
  dimension m2a(6)
  equivalence (m2a, n2(1,1))
  dimension m2b(6)
  equivalence (m2b(1), n2)
  dimension m2c(6)
  equivalence (m2c(1), n2(1,1))
  do i=1,8
    m1(i) = i+19
  enddo
  write(6, *) n1
  write(6, *) n2
  write(6, *) m1
  write(6, *) m1a
  write(6, *) m1b
  write(6, *) m1c
  write(6, *) m2
  write(6, *) m2a
  write(6, *) m2b
  write(6, *) m2c
end
```

所有变量共享相同的内存布局：
- `m1(8)` ↔ `n1(2)` 起始位置相同，m1 覆盖整个 COMMON 块（8个元素）
- `m1a(2)` / `m1b(2)` / `m1c(2)` 与 `n1` 共享前 2 个元素
- `m2(6)` / `m2a(6)` / `m2b(6)` / `m2c(6)` 与 `n2` 共享后 6 个元素

`m1` 被赋值为 20-27，所以 `n1 = (20, 21)`，`n2 = (22, 23, 24, 25, 26, 27)`，所有别名输出应与此一致。

## 根因分析

在 `comm_EQ_name` 修复（见 `200-comm-EQ-name.md`）之后，该测试已从 FAIL (build) 变为 DIFF（构建成功但输出不一致）。进一步分析发现：

1. **COMMON 数组 EQUIVALENCE 别名引用正确** — `_emit_equivalence_refs()` 在修复后能正确处理 COMMON 数组的列主序展平下标，指针偏移计算正确
2. **所有别名视图共享同一内存** — 通过 `void*` 策略将 COMMON 块映射为 `char ` 数组，所有 EQUIVALENCE 变量都指向正确的偏移位置
3. **Fortran 基准输出一致** — 重新生成 ifort 基准输出后，C++ 输出与之逐行匹配

本次 PASS 确认：之前 DIFF 状态的主要原因是 Fortran 基准输出 `.txt` 文件尚未使用 `--run fort` 刷新。在 `200-comm-EQ-name.md` 的修改中，COMMON 数组 EQUIVALENCE 别名生成的编译错误已修复，但输出比对由于缓存 `.txt` 文件不是最新而未通过。使用 `--compare-mode live` 或 `--run fort` 刷新基准后，C++ 输出与 ifort 输出完全一致。

## 修改内容

本次无代码修改。测试直接 PASS。

## 影响

| 状态 | 说明 |
|------|------|
| `common_equivalence_simple_5` | FAIL (build) → DIFF → **PASS** |
| 其他 COMMON/EQUIVALENCE 测试 | 无回归 |
