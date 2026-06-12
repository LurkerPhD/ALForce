# SELECT CASE 语句解析与代码生成

## 问题描述

测试用例 `test/nested_select_if_demo.f` 和 `test/select_case*.f` 使用 Fortran 的 `SELECT CASE` 构造进行多分支选择，包括：
- 单值匹配：`case(42)`
- 范围匹配：`case(90:100)`
- 列表匹配：`case(2958,8009,4701)`
- 默认分支：`case default`

原有代码生成系统中：
1. **SELECT CASE 被解析器静默跳过** — `SELECT` 关键字在 `parse_statement()` 的关键字列表中但无对应处理分支，落入 `else` 分支被跳过，所有 `CASE` 和 `END SELECT` 也被跳过
2. **无 AST 节点生成** — 各 case 分支中的可执行语句（赋值、PRINT、IF 等）被直接拼接到外层程序体
3. **代码生成器无 SelectCase 处理** — 全部语句按顺序执行，导致所有 case 分支都会被运行

## 修复方案

### 1. `parser/parser.py` — 实现 SELECT CASE 解析

- 新增 `_parse_select()` 方法，解析完全嵌套的 SELECT CASE 构造：
  - 解析 `SELECT CASE(expr)` 的测试表达式
  - 使用 `_peek_case_or_end()` 内部函数检测 `CASE`、`DEFAULT`、`ENDSELECT` / `END SELECT` 标记
  - 每个 CASE 后的选择器使用 `_parse_case_selector()` 解析（支持 `:` 范围、`,` 分隔的列表）
  - 自动处理嵌套结构（SELECT CASE 内嵌 IF 块、IF 块内嵌 SELECT CASE 等）
- 在 `parse_statement()` 中添加 `elif value == "SELECT": return self._parse_select()` 分支

### 2. `codegen/generator.py` — 实现 SELECT CASE 代码生成

- 新增 `_emit_select_case()` 方法，将 SELECT CASE 转换为 C++ if-else 链：
  - 范围匹配 `case(lo:hi)` → `else if (expr >= lo && expr <= hi)`
  - 单值匹配 `case(val)` → `else if (expr == val)`
  - 列表匹配 `case(a,b,c)` → `else if (expr == a || expr == b || expr == c)`
  - 上下界匹配 `case(lo:)` / `case(:hi)` → `else if (expr >= lo)` / `else if (expr <= hi)`
  - **default 分支** → `else { }`
- 在 `_emit_statement()` 中添加 `elif stmt_type == "SelectCase":` 分支

## 文件变更

- `deepf2c/parser/parser.py` — 新增 `_parse_select()` 方法（含 `_peek_case_or_end()` 和 `_parse_case_selector()` 内部函数），更新 `parse_statement()` 分支
- `deepf2c/codegen/generator.py` — 新增 `_emit_select_case()` 方法，更新 `_emit_statement()` 分支

## 生成 C++ 代码效果

```fortran
! Fortran 源码 (nested_select_if_demo.f)
select case(score)
    case(90:100)
        grade = "优秀"
    case(80:89)
        grade = "良好"
        if (attendance_days >= 25) then
            select case(score1)
                case(85:89)
                    print*, "test case 1"
                case(80:84)
                    print*, "test case 2"
            end select
        end if
    case default
        grade = "不及格"
end select
```

```cpp
// 生成 C++ 代码
if (score >= 90 && score <= 100) {
    grade = "优秀";
} else if (score >= 80 && score <= 89) {
    grade = "良好";
    if ((attendance_days >= 25)) {
        if (score1 >= 85 && score1 <= 89) {
            f2c::write(6), "test case 1";
        } else if (score1 >= 80 && score1 <= 84) {
            f2c::write(6), "test case 2";
        }
    }
} else {
    grade = "不及格";
}
```

```fortran
! Fortran 源码 (select_case1.f)
select case (locatecode(1))
    case (2958,8009,4701,5959,9200,4801)
        nSides = 2
    case (5508)
        nSides = 4
    case default
        nSides = 0
end select
```

```cpp
// 生成 C++ 代码
if (locatecode[(1 - 1)] == 2958 || locatecode[(1 - 1)] == 8009 ||
    locatecode[(1 - 1)] == 4701 || locatecode[(1 - 1)] == 5959 ||
    locatecode[(1 - 1)] == 9200 || locatecode[(1 - 1)] == 4801) {
    nsides = 2;
} else if (locatecode[(1 - 1)] == 5508) {
    nsides = 4;
} else {
    nsides = 0;
}
```

输出对比：
| 测试 | Fortran 输出 | C++ 输出 | 结果 |
|------|-------------|---------|------|
| nested_select_if_demo | 成绩等级: 良好 / 出勤情况良好 / test case 2 | 成绩等级: 良好 / 出勤情况良好 / test case 2 | ✅ PASS |
| select_case1 | nSides: 2 | nSides: 2 | ✅ PASS |
| select_case2 | - | - | ✅ PASS |
| select_case_example | - | - | ✅ PASS |
| select_case | - | - | ✅ PASS |

## 影响范围

- 新增功能：`nested_select_if_demo`, `select_case1`, `select_case2`, `select_case_example`, `select_case` — 全部 PASS
- 回归测试：`add_reals`, `array_ops`, `write_star` 等 — 全部 PASS，无回归
- 不涉及 runtime 修改

## 状态

- ✅ `nested_select_if_demo` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
- ✅ `select_case1` — PASS（原为 convert 失败）
- ✅ `select_case2` — PASS（原为 convert 失败）
- ✅ `select_case_example` — PASS（原为 convert 失败）
- ✅ `select_case` — PASS（原为 convert 失败）
