# fix: LOGICAL size with -i8 — equivalence_with_common PASS

## 问题描述

`test/equivalence_with_common.f` 测试 COMMON 块变量与数组通过 EQUIVALENCE 共享内存。Fortran 源代码：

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

转换后的 C++ 输出：
```
 T T F T
 F T T F
```

错误原因：`--int8` 模式下 `f2c_logical` 为 8 字节，但代码生成器认为 ifort 的 `LOGICAL` 在 `-i8` 模式下仍保持 4 字节，导致 COMMON 块内所有 LOGICAL 变量偏移量计算错误。

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_fortran_type_size()` 方法中，将 LOGICAL 类型的大小提升逻辑从仅限 gfortran 改为对所有编译器生效：

```python
# 修改前：
if getattr(self, 'int_width', 4) == 8 and "gfortran" in getattr(self, 'fortran_compiler', 'gfortran'):
    return 8  # gfortran -i8 promotes LOGICAL
return 4  # ifort always keeps LOGICAL at 4 bytes

# 修改后：
if getattr(self, 'int_width', 4) == 8:
    return 8  # Both gfortran and ifort promote LOGICAL to 8 bytes with -i8
return 4  # Default: 4-byte LOGICAL
```

已在 ifort 2021.4.0 上验证：`-i8` 模式下 `sizeof(LOGICAL) == 8`。

COMMON 块总大小从错误的 56 字节（4 字节 × 7 个 LOGICAL）修正为正确的 88 字节（8 字节 × 7 个 LOGICAL），EQUIVALENCE 指针正确指向偏移 56（而非错误的 40）。

## 变更文件

| 文件 | 修改 |
|------|------|
| `deepf2c/codegen/generator.py` | `_fortran_type_size()`: LOGICAL 在 `-i8` 下始终返回 8 字节 |
| `PROGRESS.md` | `equivalence_with_common` 从 `[ ]` 改为 `[x]`，更新统计表 |
| `docs/spec/430-logical-size-with-int8.md` | 本文档 |

## 测试结果

```bash
$ python3 run.py equivalence_with_common --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_with_common
```

回归测试：DIFF 从 8 减少为 7，PASS 从 621 增加为 622，无新增回归。
