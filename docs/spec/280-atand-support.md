# fix: atand — ATAND 度数制反正切函数支持

## 问题描述

`test/atand.f` 使用了 Fortran 内置函数 `ATAND(x)`，该函数返回以度数（而非弧度）表示的反正切值。转换后的 C++ 代码需要正确地将弧度结果转换为度数。

```fortran
program test_atand
    implicit none
    real :: x, result_deg

    x = 0.0
    result_deg = atand(x)
    print '(F20.10)', result_deg

    x = 1.0
    result_deg = atand(x)
    print '(F20.10)', result_deg

    x = -1.0
    result_deg = atand(x)
    print '(F20.10)', result_deg

    x = 0.577
    result_deg = atand(x)
    print '(F20.10)', result_deg

    x = 1.732
    result_deg = atand(x)
    print '(F20.10)', result_deg
end program test_atand
```

## 修改方案

当前 deepf2c 已完整支持 `ATAND` 函数：

1. **AST 映射**（`deepf2c/ast_nodes.py`）：`ATAND` 已映射到 `f2c::atand`
2. **运行时实现**（`deepf2c/runtime/intrinsics.h`）：`atand(x)` 定义为 `std::atan(x) * 180.0 / M_PI`，将弧度结果转换为度数

无需任何代码修改。此案例与已 PASS 的 `cosd`、`sind` 属于同一类度数制三角函数，运行时实现模式相同。

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `atand` 从 `⚠ 输出不一致` 移至 `✅ 已完成` |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean atand
Phase 5: Compare ... PASS atand
```
