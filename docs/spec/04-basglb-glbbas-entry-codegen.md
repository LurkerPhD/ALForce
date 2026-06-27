# 修复：GLBBAS ENTRY 点代码生成缺失 IEXIT 和 IOTH 初始化

## 问题描述

将 NASTRAN-95 的 `mis/basglb.f` 转换为 C++ 时,生成的 `glbbas` 入口函数缺少对 `_f2c_assign_iexit` 和 `ioth` 的初始化。

## 根因分析

在 Fortran 源码中,`GLBBAS` 入口点通过以下代码进入主逻辑:
```fortran
ENTRY GLBBAS (VIN1,VOUT1,PONT,ICSTM)
TONLY = .FALSE.
235 ASSIGN 240 TO IEXIT
IOTH = 1
GO TO 10
```

解析器 `_extract_entries` 在提取入口体时,遇到第一个非 FORMAT 标签语句(标签 235)就停止。这导致 `GLBBAS` 的入口体只有 `TONLY=FALSE` 一个语句,而 `ASSIGN 240 TO IEXIT`、`IOTH=1`、`GO TO 10` 被归入共享体。

代码生成器的后向 GOTO 扩展逻辑将共享起始位置从标签 235 回退到标签 10,导致入口体直接 `tonly=false` → `label_10:`,跳过了 `label_235` 上的 `_f2c_assign_iexit=240` 和 `ioth=1` 初始化。

## 修复方法

在 `generator.py` 的 `_emit_subroutine_entry` 中,入口体发出后,如果后向 GOTO 扩展将 `_shared_start` 回退到了初始位置之前,则补充发出位于 `[_entry_start+len(entry_body),)` 区间的"尾部"代码(包含 label_235 及其初始化语句)。

修改文件:
- `src/codegen/generator.py`

## 验证

- `python3 run.py --int8`: 720 PASS, 0 FAIL, 0 DIFF
- `python3 run.py`: 720 PASS, 0 FAIL, 0 DIFF  
- NASTRAN-95 benchmark: 129 PASS, 0 FAIL, 3 SKIP(黑名单)
