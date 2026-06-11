# DATA 整数初值隐式类型推断

## 概述

Fortran 中，未显式声明的变量遵循隐式类型规则：`I-N` → INTEGER，`A-H, O-Z` → REAL。但有些 Fortran 代码会用 `DATA var /0/` 给一个隐式 REAL 变量赋整数初值，随后用 I 格式输出或整数运算。gfortran 在 I/O 时检测到类型不匹配并报错。

本功能改进代码生成器和运行时，使此类变量被正确推断为整数类型。

## 问题场景

```fortran
      subroutine sub_state(n, *)
      save call_count
      data call_count /0/
      call_count = call_count + 1
      if (call_count .ge. n) return 1
      write(6, '(a,i2)') 'call #', call_count
      return
      end
```

- `call_count` 以 `c` 开头 → 隐式类型为 REAL
- `data call_count /0/` 用整数 `0` 初始化
- `write(6, '(a,i2)')` 用 I2 格式 → 必须为 INTEGER（gfortran 运行时报错）
- 编译器生成的 C++ 也将 `call_count` 声明为 `f2c::data_var<f2c_real>`，导致写入时 `data_var<f2c_real>` 落入 `write_one_fmt` 的 fallback 分支（未定义行为），输出 `0` 而非 `1`

## 修改内容

### 1. 代码生成器（`generator.py`）

**`_emit_declaration`** 和 **`_emit_body`** 中的三处 DATA 初始化代码：

当 SAVE/隐式变量的 DATA 初值为 Python `int` 整数时，若隐式类型为 REAL，则改用 INTEGER 类型：

```python
if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
    ctype = self._c_type("INTEGER")
```

**SAVE 声明隐式类型修复**：`_emit_declaration` 原逻辑将 `var_type = "SAVE"` 映射为 `c_type("SAVE")` → 总是 `f2c_real`。现在 SAVE 声明的变量使用 Fortran 隐式类型规则（与 COMMON 类似）。

### 2. 运行时（`write.h`）

`write_one_fmt` 中新增 `is_data_var<T>` 检测分支，正确提取底层值后递归分发：

```cpp
else if constexpr (is_data_var<std::decay_t<T>>::value) {
    write_one_fmt(static_cast<const typename std::decay_t<T>::value_type&>(val));
}
```

同增强也应用于 `write_one_fmt` 的包装回绕（wrap-around）分支。

### 3. DATA 类型特征（`f2c_data.h`）

- `data_var<T>` 增加 `using value_type = T;` 别名
- 新增 `is_data_var<T>` 编译期类型检测 trait

## 转换效果

**之前（错误的 C++）：**

```cpp
static f2c::data_var<f2c_real> call_count = 0;  // REAL 类型
call_count = (call_count + 1);
f2c::write(6, "(a,i2)"), "call #", call_count;  // → "call # 0" (UB)
```

**之后（正确的 C++）：**

```cpp
static f2c::data_var<f2c_integer> call_count = 0;  // INTEGER 类型
call_count = (call_count + 1);
f2c::write(6, "(a,i2)"), "call #", call_count;  // → "call # 1"
```

## 注意事项

- 此启发式仅当 DATA 值为整数且隐式类型为 REAL 时触发
- 不影响显式声明或隐式已是 INTEGER 的变量
- 不影响 DATA 值为字符串、浮点、Hollerith 或其他类型的变量
- 生成 C++ 的输出与 Fortran 故意一致：Fortran 源文件因隐式类型与 I/O 格式不匹配而运行时崩溃（空 stdout）。C++ 版本的输出反映代码的意图语义而非崩溃行为

## 测试案例

- `test/alternate_return_save.f`：交替返回 + SAVE + DATA 整数初值 + I2 格式
