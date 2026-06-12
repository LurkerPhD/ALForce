# fix: char_EQ_long — HOLLERITH comparison with F90 `==` operator and `.and.`

## 问题描述

`test/char_EQ_long.f` 中：

```fortran
INTEGER setref(2)
setref(1) = 4HGVRF
modflg = 3
if (setref(1) == 4HGVRF .and. modflg) write(*, *) "abd"
```

该测试使用 F90 风格 `==` 比较整数与 HOLLERITH 字面量，并用 `.and.` 组合逻辑条件。生成 C++ 代码有三个问题：

1. **HOLLERITH 比较用了错误的 bit pattern**：`_expr_str` 将 HOLLERITH 字面量 `4HGVRF` 生成为 `f2c::hollerith_to_real("GVRF", 4)`（double 位模式），但赋值用的是整数位模式 `2314885531459278407`。两者位模式不同（real 用零填充高位，integer 用空格填充），导致比较永远为 false，条件不满足，无法输出 "abd"。

2. **F90 `==` 未纳入 `_log_ops`**：`_log_ops` 仅包含 `.EQ.`、`.NE.` 等固定格式运算符，不包含 `==`、`<`、`<=`、`>`、`>=` 等 F90 风格比较运算符。结果 `==` 表达式返回 bare C++ `bool`，而非 `f2c_logical(...)` 包装。

3. **`bool && f2c_logical` 二义性**：因 F90 `==` 产生 bare `bool`，而 `.and.` 右侧 `modflg` 是 `f2c_logical`，导致 `bool && f2c_logical` 运算符重载解析二义。

另外注意：`setref(1)` 在 AST 中表达为 `FunctionCall` 节点（`name: "setref"`），而非 `ArrayRef`，需要一个额外的节点类型处理。

## 修改方案

### 1. `codegen/generator.py` — HOLLERITH 比较时类型感知转换

在 `_expr_str` 的 `BinaryOp` 分支中，当运算符是比较运算符时，检查左右操作数是否 HOLLERITH 字面量。根据另一个操作数的类型决定 HOLLERITH 的表示方式：

- 另一侧是 CHARACTER/string 类型 → 将 HOLLERITH 转为 C 字符串字面量
- 另一侧是 integer 类型 → 用 `_hollerith_to_int_str` 生成整数位模式
- 另一侧是 real 或未知 → 保留原先的 `f2c::hollerith_to_real(...)`

同时需要处理 `FunctionCall` 节点类型（表示 `arr(1)` 这种带下标的数组引用，在 AST 中表现为 FunctionCall 而非 ArrayRef），通过 `_get_node_name` 获取变量名并查询其类型：

```python
def _get_node_name(n):
    nt = n.get("__type__", "") if isinstance(n, dict) else ""
    if nt in ("Identifier", "ArrayRef", "FunctionCall"):
        return n.get("name", "").lower()
    if nt == "MemberAccess":
        return n.get("member", "").lower()
    return ""
```

### 2. `codegen/generator.py` — F90 比较运算符加入 `_log_ops`

将 F90 风格比较运算符 `==`、`<`、`<=`、`>`、`>=` 加入 `_log_ops`，使它们也生成 `f2c_logical(...)` 包装：

```python
_log_ops = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
             ".EQV.", ".NEQV.", "/=", "==", "<", "<=", ">", ">="}
```

### 3. `runtime/common.h` — 添加 `bool && f2c_logical`/`bool || f2c_logical`

在 `f2c_logical` 结构体中增加 `operator&&` 和 `operator||` 的跨类型重载，处理 `bool` 与 `f2c_logical` 混合运算：

```cpp
friend f2c_logical operator&&(bool a, f2c_logical b) { return f2c_logical(a && b.val ? -1 : 0); }
friend f2c_logical operator||(bool a, f2c_logical b) { return f2c_logical(a || b.val ? -1 : 0); }
friend f2c_logical operator&&(f2c_logical a, bool b) { return f2c_logical(a.val && b ? -1 : 0); }
friend f2c_logical operator||(f2c_logical a, bool b) { return f2c_logical(a.val || b ? -1 : 0); }
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 3 处修改：HOLLERITH 比较类型感知 + `_log_ops` 补全 + `FunctionCall` 节点支持 |
| `deepf2c/runtime/common.h` | 4 个新增重载（`bool && f2c_logical` 等） |

## 测试结果

```bash
$ python3 run.py --int8 --real8 --clean char_EQ_long
```

```
Phase 4: Run & compare (1 tests)
    [1/1] PASS char_EQ_long
```
