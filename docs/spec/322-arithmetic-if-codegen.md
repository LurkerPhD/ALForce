# fix: arithmetic-if-codegen — Arithmetic IF statement codegen support

## 问题描述

`test/if_arithmetic.f` 包含算术 IF 语句（Arithmetic IF）：

```fortran
subroutine sub(iarg)
  if (iarg-2) 10,20,30
10 write(6, *) 'smaller than two'
  return
20 write(6, *) 'equal to two'
  return
30 write(6, *) 'larger than two'
end

program prog
  do i=1,3
    call sub(i)
  enddo
end
```

算术 IF 的语法为 `IF (expr) label_neg, label_zero, label_pos`：
- expr < 0 → goto label_neg
- expr == 0 → goto label_zero  
- expr > 0 → goto label_pos

虽然 AST 节点 `ArithmeticIf` 已在 `ast_nodes.py` 中定义，解析器也能正确解析算术 IF，但代码生成器 `generator.py` 的 `_emit_statement` 方法没有处理 `ArithmeticIf` 类型，导致生成的 C++ 中缺失条件分支跳转逻辑，所有标签按顺序排列但缺少 if 判断。

生成的 C++ 表现（错误）：
```cpp
label_10:
f2c::write(6), "smaller than two";
return;
label_20:
f2c::write(6), "equal to two";
return;
label_30:
f2c::write(6), "larger than two";
```

## 修改方案

在 `codegen/generator.py` 中：

1. **`_emit_statement` 方法** — 添加 `ArithmeticIf` 分支，分发到 `_emit_arithmetic_if`
2. **新增 `_emit_arithmetic_if` 方法** — 生成临时变量保存表达式值，然后按 <0, ==0, >0 三种情况生成 `goto` 语句
3. **`_collect_stmt_names` 方法** — 添加 `ArithmeticIf` 分支，收集表达式中的变量名
4. **ENTRY 标签引用检测** — 在 `_emit_function_body` / `_emit_subroutine_body` 中检测 ArithmeticIf 引用的标签

生成的 C++ 代码：
```cpp
{
    f2c_integer _f2c_artmp = (iarg - 2);
    if (_f2c_artmp < 0) goto label_10;
    if (_f2c_artmp == 0) goto label_20;
    goto label_30;
}
label_10:
f2c::write(6), "smaller than two";
return;
label_20:
f2c::write(6), "equal to two";
return;
label_30:
f2c::write(6), "larger than two";
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 添加 `_emit_arithmetic_if` 方法；在 `_emit_statement` dispatch 中添加 ArithmeticIf 分支；在 `_collect_stmt_names` 中添加 ArithmeticIf 分支；在 ENTRY 标签引用检测中添加 ArithmeticIf 分支 |

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean if_arithmetic
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS if_arithmetic
...
Overall: 1 PASS
```
