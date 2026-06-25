# 446: declare_in_entry — ENTRY 隐式变量声明修复

## 问题描述

`declare_in_entry.f` 测试案例编译失败。在 ENTRY 语句体中引用了父程序体中隐式声明的变量 `ISAV`，但生成的 C++ 代码未声明该变量。

```fortran
SUBROUTINE GTMAT1 (SYM,TT)
      ISAV = IKIND          ! ISAV 隐式声明为 INTEGER
      RETURN
      
      ENTRY GTMAT2 (LOC2,LEN2,ACPT,TC)
      IKIND = ISAV          ! ISAV 在 ENTRY 中使用，需从父作用域继承声明
      END
```

构建错误：`'isav' was not declared in this scope`

## 根因分析

`CppGenerator._emit_entry_body()` 中扫描父程序体隐式变量时，仅检查了顶层 `Assignment` 节点的 `target` 字段：

```python
if isinstance(_s, dict) and _s.get("__type__") == "Assignment":
    _tgt = _s.get("target", {})
    if isinstance(_tgt, dict) and _tgt.get("__type__") == "Identifier":
        _vn = _tgt.get("name", "").lower()
```

此方法只收集赋值目标（`target`）的变量名，忽略了赋值表达式右侧（`value`）及其他语句类型中的变量引用。因此 `ISAV` 出现在 `IKIND = ISAV` 右侧时被遗漏。

## 修复方案

将内联的仅赋值目标扫描替换为已有的递归 `_collect_stmt_names()` 辅助方法，该方法会遍历所有语句类型中的所有 `Identifier` 节点，确保不遗漏任何变量引用。同时添加小写规范化以兼容 emit 阶段使用的 lowered identifier。

### 文件变更

- `src/codegen/generator.py` — 第 6673-6677 行替换：用 `_collect_stmt_names` 递归扫描替代仅检查 `Assignment` 目标节点
- `src/runtime/common.h` — 补充缺失的标量/复数除法运算符重载
- `src/runtime/intrinsics.h` — 补充混合精度 `pow(f2c_double, f2c_real)` 重载

## 测试

- `pypy3 run.py declare_in_entry --int8` → PASS
- `pypy3 run.py declare_in_entry` (i4) → PASS
- 全量回归 `pypy3 run.py --int8` → PASS (684 PASS, 14 已知 DIFF, 2 已知 BUILD FAIL)
