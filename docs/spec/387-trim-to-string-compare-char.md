# fix: TRIM intrinsic .to_string() compared with single CHARACTER literal — 387

## 问题描述

`test/func_in_if_cond.f` 包含以下 Fortran 代码：

```fortran
character*20 nosupport
nosupport = 'Piezo-electric'
if (trim(nosupport).ne.' ') then
    print*, nosupport
endif
```

转换后的 C++ 代码中，`trim(nosupport)` 被展开为 `nosupport.to_string()`（返回 `std::string`），而 `' '` 被转换为 C++ char 字面量 `' '`。`std::string != char` 在 C++ 中无法编译：

```
error: no match for 'operator!=' (operand types are 'std::string' and 'char')
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_expr_str()` 方法中，BinaryOp 比较运算符分支增加检测逻辑：

当比较操作的一侧是 `.to_string()` 调用（来自 TRIM 内禀函数），另一侧是单字符 CHARACTER 字面量时，将单字符字面量提升为 C++ 字符串字面量（`' '` → `" "`），避免 `std::string != char` 编译错误。

```python
# When comparing a .to_string() result (from TRIM intrinsic) against
# a single CHARACTER literal, promote the char literal to a C++ string
# literal.  std::string != char does not compile.
def _is_single_char_lit(s: str) -> bool:
    return (len(s) == 3 and s.startswith("'") and s.endswith("'")
            and s[1] != "'") or s == r"'\''"
if _is_single_char_lit(right) and ".to_string()" in left:
    inner = right[1:-1] if len(right) == 3 else "'"
    right = f'"{inner}"'
if _is_single_char_lit(left) and ".to_string()" in right:
    inner = left[1:-1] if len(left) == 3 else "'"
    left = f'"{inner}"'
```

仅作用于比较运算符（`.EQ.`, `.NE.`, `.LT.`, `.LE.`, `.GT.`, `.GE.` 等），不影响赋值、I/O 等其他上下文。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | BinaryOp 比较分支增加单字符字面量→字符串字面量提升逻辑 |

## 测试结果

```
Phase 5: Run & compare (1 tests)
    [1/1] PASS func_in_if_cond

  ───────────────────────────────────────────────────────────────────────────────
                               Test Results Summary
  ───────────────────────────────────────────────────────────────────────────────
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  1 Configure              1       1       0       0       0     2.9s
  2 Fortran Build          1       1       0       0       0     0.4s
  3 Convert                1       1       0       0       0     0.4s
  4 C++ Build              1       1       0       0       0     1.0s
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     4.8s
  ───────────────────────────────────────────────────────────────────────────────
```
