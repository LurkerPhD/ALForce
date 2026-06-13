# fix: atan2 — ATAN2 intrinsic function support

## 问题描述

`test/atan2.f` 包含一个简单的 ATAN2 intrinsic 函数调用：

```fortran
FUNCTION ZON3()
  REAL DENOM
  DENOM = 1.0
  ZON3 = ATAN2(1.0,DENOM)
  write(*,*), ZON3
end

program main
   call ZON3
end
```

该测试在 `run_blacklist.json` 中列入 gfortran 黑名单（gfortran 下原始 Fortran 代码无法编译），但 ifort 下可以正常编译。

## 修改方案

无需代码修改。ATAN2 intrinsic 已在 `deepf2c/runtime/intrinsics.h` 中通过 `std::atan2` 实现：

- `atan2_real()` / `atan2_double()` — 在 `intrinsics.h` 第 245-246 行
- `ast_nodes.py` 中 `FORTRAN_INTRINSIC_TO_C` 映射表第 674 行：`"ATAN2": "std::atan2"`

生成的 C++ 代码直接调用 `std::atan2(1.0, denom)`，编译正确且输出与 ifort 一致。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | atan2 从 ⊘ 黑名单移至 ✅ 已完成；更新统计表（黑名单 62→61，PASS 622→623） |
| `docs/spec/357-atan2-intrinsic.md` | 新增：本说明文档 |

## 测试结果

```
python3 run.py --fc ifort --int8 --real8 --clean atan2
```

输出对比 PASS。C++ 输出 `0.785398163397448` 与 ifort 一致（`ATAN2(1.0, 1.0) = π/4 ≈ 0.785398...`）。
