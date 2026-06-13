# fix: entry_have_goto — ENTRY with GOTO to parent label

## 问题描述

`test/entry_have_goto.f` 测试了 Fortran ENTRY 语句与 GOTO 组合使用的情况。子程序中包含一个 ENTRY 点，该 entry 的代码体中有 GOTO 跳转到父程序体中的标签（位于 ENTRY 声明之前）。

**Fortran 源码：**
```fortran
      subroutine lwrupr()
   10 continue
      print*,"in main"  
      return
      entry allupper()
      print*,"in entry"
      goto 10
      end

      program main
      call lwrupr()
      call allupper()
      end
```

**预期输出：**
```
 in main
 in entry
 in main
```

**转换过程**：ENTRY 语句在 `_extract_entries` 中被识别为无参数 entry，其后的语句保留在父程序体中。`_emit_subroutine_entry` 检测到 entry 代码体中有 GOTO 指向父程序的标签（`10`），然后错误地走别名回退路径——生成 `allupper_() { lwrupr_(); }`，导致 entry 总是从父程序开头执行，输出变为：
```
 in main
 in main
```

## 修改方案

对于 entry 代码体中存在 GOTO 指向父程序标签（且该标签定位于 entry 点之前）的情况，采用**静态标志位 + 跳转派发机制**替代原有的别名回退策略：

1. **静态标志位**：为每个需要此处理的 entry 在文件作用域生成 `static bool _f2c_entry_flag_{parent}_{entry} = false;`
2. **父程序中派发**：在父程序函数的变量声明之后、主体代码之前，插入标志检查代码。若标志为 true，则重置标志并 `goto` 到 entry 标签
3. **entry 标签体**：在父程序主体的末尾（`}` 之前）插入 entry 标签及其代码体
4. **entry 包装函数**：entry 包装函数设置标志位后调用父程序函数

生成的 C++ 语义等价于：
```cpp
void lwrupr_() {
    if (_f2c_entry_flag_lwrupr_allupper) {
        _f2c_entry_flag_lwrupr_allupper = false;
        goto _f2c_entry_lwrupr_allupper;
    }

    label_10:
    ;
    f2c::write(6), "in main";
    return;

_f2c_entry_lwrupr_allupper:
    f2c::write(6), "in entry";
    goto label_10;
}
```

这种方法适用于所有 `ENTRY` 代码体中有 GOTO（或 COMPUTED GOTO）指向父程序标签的场景，且不会破坏已 PASS 的 ENTRY 测试。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | 在 `_emit_unit` 中新增预扫描 entry 的逻辑，检测外部标签引用并生成静态标志；修改 `_emit_subroutine` 签名以接受 entry 派发信息，在函数体中插入派发代码和 entry 标签体；修改 `_emit_subroutine_entry` 中外部标签引用回退逻辑为标志位派发方式 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean entry_have_goto
Phase 4: Run & compare (1 tests)
    [1/1] PASS entry_have_goto
```

已有 ENTRY 测试验证（无回归）：
- entry_sub_1: PASS
- entry_sub_3: PASS
- entry_fun_2: PASS
- entry_fun_3: PASS
- entry_and_format_label: PASS
- entry_and_stmt: PASS
- entry_data_hollerith_bug: PASS
