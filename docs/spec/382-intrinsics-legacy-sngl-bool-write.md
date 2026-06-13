# fix: intrinsics_legacy — SNGL intrinsic mapping and bool→T/F write formatting

## 问题描述

`test/intrinsics_legacy.f` 使用了多个 F77 遗留 intrinsic 函数：`isign`、`sngl`、`idnint`、`llt`/`lle`/`lgt`/`lge`。转换后 C++ 编译失败，且输出不匹配。

**C++ 编译错误**：
```
error: 'sngl_' was not declared in this scope
    x = F2C_ABI_PROC(sngl)(&_f2c_tmp_0);
```

`SNGL` 未注册在 `FORTRAN_INTRINSIC_TO_C` 表中，被当作外部函数引用。

**输出比对差异**：
1. 逻辑值输出为 `0`/`1` 而非 Fortran 的 `T`/`F` —— `bool` 被 `std::is_integral_v<T>` 分支捕获，未命中专门的 `bool` 处理分支
2. 空格布局差异 (已在 bool 修正后对齐)

## 修改方案

### 1. 添加 SNGL 到 intrinsic 映射

在 `deepf2c/ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 表中添加 `"SNGL": "f2c::sngl"`。

`sngl(xx)` 在 Fortran 中将 `DOUBLE PRECISION` 转换为 `REAL*4`。`f2c::sngl()` 已存在于 `runtime/intrinsics.h`。

### 2. 修复 bool→T/F 格式化顺序

在 `deepf2c/runtime/write.h` 的 `write_default_fp` 函数中，`bool` 检查 (`std::is_same_v<T, bool>`) 排在 `std::is_integral_v<T>` 之后，但 `bool` 是 C++ 的整数类型，被前者提前捕获，导致逻辑值输出为 `0`/`1`。

将 `bool` 分支移至 `std::is_integral_v<T>` 之前，确保逻辑值的 T/F 格式化优先。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/ast_nodes.py` | `FORTRAN_INTRINSIC_TO_C` 表添加 `"SNGL": "f2c::sngl"` |
| `deepf2c/runtime/write.h` | `write_default_fp` 中 `bool` 分支移至 `std::is_integral_v<T>` 之前 |

## 测试结果

```
python3 run.py --fc ifort --int8 --real8 --clean intrinsics_legacy
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS intrinsics_legacy
```
