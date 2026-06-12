# CHARACTER\*(*) 函数支持的完整修复

## 问题描述

`test/return_char.f` 包含一个 `CHARACTER*(*) FUNCTION MAKNAM()` 声明——即返回假定长度字符（assumed-length character）的 Fortran 函数。原有管线在以下四个层面均无法正确处理：

1. **解析器 (parser)**：顶层 lookahead 只识别 `CHARACTER*N FUNCTION`（`*` + 数字），遇到 `CHARACTER*(*) FUNCTION` 时回退为 implicit program，将 `MAKNAM` 误当作普通变量。
2. **解析器 (typed function)**：`_parse_typed_function` 同样只处理 `*N`，遇到 `*(*)` 时无法解析长度并直接抛出 `ParseError`。
3. **代码生成器 (generator)**：`CHARACTER*(*)` 被当作裸 `CHARACTER`，`c_ret` 退化为 `"char"`，导致声明 `char _result_val`、引用 `char& _ret`，无法容纳字符串。
4. **代码生成器 (call site)**：ABI 入口 `maknam_` 返回 `void`（通过隐藏的 result buffer + length 参数传递结果），但调用处仍按标量返回值写法 `str = maknam_()` 生成，编译不通过。

## 修改方案

### 1. parser.py — 顶层 lookahead（第160–176行）

原逻辑：遇到 `CHARACTER` 后只检查 `*` + `INTEGER_LIT` + `FUNCTION`。  
改为：从当前 token 开始向前扫描，直到遇到 `FUNCTION` 关键字或行尾，判定是否为类型前缀函数。

### 2. parser.py — `_parse_typed_function`（第628–636行）

原逻辑：`*` 后只能跟整数。  
改为：支持 `*(N)`（带括号的固定长度）和 `*(*)`（假定长度），`return_length = -1` 标记假定长度，返回的 `return_type` 设为 `"CHARACTER*(*)"`。

### 3. generator.py — 追踪 `CHARACTER*(*)` 返回值

- 新增 `_char_star_returns: set` 记录返回 `CHARACTER*(*)` 的函数名。
- `_emit_function` 中新增 `is_char_star_return` 标志。
- `c_ret` 判定：遇到 `CHARACTER*(*)` 时直接设为 `"void"`（ABI 入口返回 void，通过隐藏参数传递结果）。
- `_result_val` 声明：对 `is_char_star_return` 跳过声明，改用 `char* _ret = static_cast<char*>(_result)`。

### 4. generator.py — 函数体赋值

`MAKNAM = "MAKNAM"` 在 CHARACTER* 函数体内是对函数结果的赋值。  
新增 `_emit_assignment` 拦截：当 `self._is_char_star_return and _is_func_result` 时，生成 `f2c_strcpy(_ret, _result_len, "MAKNAM", 6)`。

### 5. generator.py — 调用处 ABI 约定

`str = MAKNAM()` 需传入隐藏结果 buffer 和长度。  
新增拦截：当赋值右侧为 `FunctionCall` 且函数名列于 `_char_star_returns` 时，生成：
```cpp
maknam_(str.data(), str.capacity());
```
而不是 `str = maknam_();`。

### 6. generator.py — 头文件生成

C++ wrapper `inline f2c_real MAKNAM()` 对 `CHARACTER*(*)` 函数无意义（ABI entry 返回 void），跳过生成。

### 7. generator.py — `_emit_declaration` 重复声明

`CHARACTER*8 MAKNAM, str` 会正确生成 `f2c::fstring<8> str = {}`，但后续 fallback 路径仍会 `emit` 一次 `char str = {}`（因 `_c_type("CHARACTER")` 返回 `"char"`）。新增 `elif var_type == "CHARACTER": pass` 跳过第二次 emit。

### 8. runtime/common.h — 新增 `f2c_strcpy`

新增辅助函数，按 Fortran 语义（带空格填充）将源字符串复制到目标 buffer：
```cpp
inline void f2c_strcpy(char* dst, size_t dst_len, const char* src, size_t src_len);
```

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修改 lookahead 逻辑 + `_parse_typed_function` |
| `deepf2c/codegen/generator.py` | 多处修改（追踪 CHARACTER*(*)、ABI 入口、赋值、调用、头文件、声明） |
| `deepf2c/runtime/common.h` | 新增 `f2c_strcpy` 函数 |

## 影响

- **已通过**：`test/return_char.f`（Fortran ↔ C++ 输出一致）
- **受影响的类似用例**：`test/sbut11.f`（同样是 `CHARACTER*(*) FUNCTION`，当前处于 convert 黑名单）
- 未引入其他回归。
