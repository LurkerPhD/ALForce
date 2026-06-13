# fix: real_hollerith — CHARACTER 字面量赋值/比较 REAL 变量

## 问题描述

`test/real_hollerith.f` 将 CHARACTER 字面量 `"4H1234"` 赋值给 `REAL` 变量并与之比较：

```fortran
real ra
data ra /4Habcd/
ra = "4H1234"
if (ra == "4H1234") then
    print *,"YES"
endif
```

生成的 C++ 代码中，CHARACTER 字面量被直接生成为 C++ 字符串字面量：

```cpp
static f2c::data_var<f2c_real> ra = 2314885531963712097;
ra = "4H1234";              // 错误: const char[7] → double 无法转换
if (f2c_logical(ra == "4H1234")) {  // 错误: data_var<double> == const char[7] 无匹配
```

C++ 编译报错：
```
error: no match for 'operator==' (operand types are 'f2c::data_var<double>' and 'const char [7]')
error: cannot convert 'const char [7]' to 'double' in assignment
```

## 原因

`generator.py` 中已存在对 `HOLLERITH` 字面量赋值/比较 `REAL` 变量的处理（通过 `f2c::hollerith_to_real()`），但 `"4H1234"` 在 Fortran 语法中属于 `STRING_LIT`（双引号字符串），解析器将其标记为 `CHARACTER` 类型的 `Literal` 节点，而非 `HOLLERITH`。

在 `_emit_assignment()` 中，存在 `CHARACTER→INTEGER` 的位模式拷贝处理逻辑，但缺少 `CHARACTER→REAL` 的类似处理。在 `_expr_str()` 的比较分支中，也只处理了 `HOLLERITH` 字面量与数字变量的比较，未覆盖 `CHARACTER` 字面量的情况。

## 修改方案

### 1. `deepf2c/codegen/generator.py` — `_emit_assignment()` 中增加 CHARACTER→REAL 分支

在 `CHARACTER→INTEGER` 处理之后，增加 `CHARACTER→REAL` 分支，将 CHARACTER 字面量内容通过 `f2c::hollerith_to_real()` 包装：

```python
# CHARACTER literal to real target: use hollerith_to_real
if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
        and tgt_key):
    tgt_ctype = self._local_var_types.get(tgt_key, "")
    if tgt_ctype and ("real" in tgt_ctype.lower() or "double" in tgt_ctype.lower()):
        raw = str(value.get("value", ""))
        inner = ""
        if raw.startswith("'") and raw.endswith("'"):
            inner = raw[1:-1]
            inner = inner.replace("''", "'")
        elif raw.startswith('"') and raw.endswith('"'):
            inner = raw[1:-1]
            inner = inner.replace('""', '"')
        if inner:
            val_str = f'f2c::hollerith_to_real("{inner}", {len(inner)})'
```

### 2. `deepf2c/codegen/generator.py` — `_expr_str()` 比较分支中增加 CHARACTER→REAL 处理

在 `BinaryOp` 的 `HOLLERITH` 比较处理之后，增加 `CHARACTER` 字面量与 `REAL` 变量比较的处理：

- 当右操作数为 `CHARACTER Literal`、左操作数为 `REAL` 变量时，将右操作数替换为 `f2c::hollerith_to_real()`
- 当左操作数为 `CHARACTER Literal`、右操作数为 `REAL` 变量时，对称处理

## 生成效果

```cpp
// 修改前 (编译错误)
ra = "4H1234";
if (f2c_logical(ra == "4H1234")) {

// 修改后 (通过位模式解释)
ra = f2c::hollerith_to_real("4H1234", 6);
if (f2c_logical(ra == f2c::hollerith_to_real("4H1234", 6))) {
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/codegen/generator.py` | 修改 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean real_hollerith
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS real_hollerith
```

回归测试：所有 `hollerith*` 及 `toreal` 共 8 个测试全部 PASS。
