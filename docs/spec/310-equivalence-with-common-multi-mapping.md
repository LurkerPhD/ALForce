# fix: equivalence_with_common — EQUIVALENCE with COMMON block multi-mapping alias

## 问题描述

`test/equivalence_with_common.f`：

```fortran
      program main
        LOGICAL         XTMAT , XSHTOP, XSHBOT, XTHICK,
     +               XBEAMC, XBEAMD, XBEAME, XBEAMF
        COMMON /ODOPTF/ NPELMO, NPTYP1, NPTYP2,
     +                XTMAT , XSHTOP, XSHBOT, XTHICK,
     +                XBEAMC, XBEAMD, XBEAME, XBEAMF
        LOGICAL         XBEAMS(4)
        EQUIVALENCE    (XBEAMS(1), XBEAMC)
        EQUIVALENCE    (XBEAMS(2), XBEAMD)
        EQUIVALENCE    (XBEAMS(3), XBEAME)
        EQUIVALENCE    (XBEAMS(4), XBEAMF)
        XBEAMC = .TRUE.
        XBEAMD = .FALSE.
        XBEAME = .TRUE.
        XBEAMF = .FALSE.
        write(6, '(4l2)') XBEAMS(1), XBEAMS(2), XBEAMS(3), XBEAMS(4)
        XBEAMS(1) = .FALSE.
        XBEAMS(3) = .FALSE.
        write(6, '(4l2)') XBEAMC, XBEAMD, XBEAME, XBEAMF
        end
```

预期输出：
```
 T F T F
 F F F F
```

实际（修改前）输出（`--int8 --real8`）：
```
F T T T
Floating point exception (core dumped)
```

### 错误原因

1. **EQUIVALENCE 多映射覆盖**：`_collect_equivalence_info()` 中，同一个别名变量（`XBEAMS`）出现在多个 EQUIVALENCE 组中时，后一个映射覆盖前一个，最终 `xbeams` 指向最后一个 COMMON 变量 `xbeamf`（偏移量 52），而非第一个 `xbeamc`（偏移量 40）。

2. **`f2c_logical` 类型大小不匹配**：`--fc ifort --int8` 时，`F2C_INTEGER_IS_I8` 使 `f2c_logical` 变为 8 字节，但 ifort 的 `-i8` 不改变 LOGICAL 的大小（仍为 4 字节）。导致 `reinterpret_cast<f2c_logical*>` 以 8 字节步长读取 4 字节对齐的 COMMON 布局。

## 修改方案

### 1. `deepf2c/codegen/generator.py` — `_collect_equivalence_info()` 多映射合并

**问题**：原有逻辑用 `equiv_map[vname] = (base, ...)` 直接赋值，当同一别名出现在多个 EQUIVALENCE 组中时，后一个覆盖前一个。

**修改**：
- 改为 `equiv_map.setdefault(vname, []).append(...)` 收集所有映射
- 添加后续合并逻辑：对同一别名的多个映射，保留 COMMON 偏移量最小的基变量（通过 `_common_var_offsets` 判断）
- 合并后 `alias_indices = [alias_indices[0]]` 指向数组起始位置

### 2. `deepf2c/codegen/generator.py` — `_fortran_type_size()` LOGICAL 类型大小

**问题**：`_fortran_type_size` 是 `@staticmethod`，对 LOGICAL 默认返回 4 字节，不感知 `--int8` 和编译器类型。

**修改**：
- 移除 `@staticmethod` 装饰器，改为实例方法
- 对无 kind 的裸 `LOGICAL`：ifort 始终返回 4 字节；gfortran + `--int8` 返回 8 字节

### 3. `deepf2c/runtime/common.h` — `f2c_logical_t` ifort 兼容

**问题**：`F2C_INTEGER_IS_I8` 下 `f2c_logical_t` 统一为 8 字节，但 ifort 的 LOGICAL 为 4 字节。

**修改**：
```cpp
#if defined(F2C_INTEGER_IS_I8) && !defined(F2C_COMPILER_IFORT)
using f2c_logical_t = int64_t;   // gfortran -i8: 8-byte logical
#else
using f2c_logical_t = int32_t;   // ifort or no -i8: 4-byte logical
#endif
```

## 变更文件

| 文件 | 变更内容 |
|------|---------|
| `deepf2c/codegen/generator.py` | `_collect_equivalence_info()` 改为收集列表并合并多映射别名；`_fortran_type_size()` 取消静态方法并感知 ifort LOGICAL 大小 |
| `deepf2c/runtime/common.h` | `f2c_logical_t` 在 ifort 下始终为 4 字节 |

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean equivalence_with_common
...
PASS equivalence_with_common

$ python3 run.py --fc gfortran --int8 --real8 --clean equivalence_01 equivalence_02 equivalence_03 equivalence_with_common
...
PASS equivalence_01  PASS equivalence_02  PASS equivalence_03  PASS equivalence_with_common
```
