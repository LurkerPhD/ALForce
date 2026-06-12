# slice2.f — CHARACTER子串赋值支持

## 问题

`test/slice2.f` 包含Fortran CHARACTER子串赋值操作：

```fortran
CHARACTER*15 STR1
STR1(1:12) = 'hello world!'
STR1(3:8) = 'again!'
```

生成的C++代码将 `STR1(1:12)` 解析为单字符访问 `str1(1)`（返回 `char&`），然后试图将字符串字面量赋给 `char&`，导致编译错误：

```
error: no viable conversion from 'const char*' to 'char'
```

同时，Fortran未初始化的CHARACTER局部变量在gfortran中产生非确定性的栈垃圾，而C++运行时始终初始化为空格，导致输出不一致。

## 修复方案

### 运行时修改 (`fortran_string.h`)

1. **新增 `write_substr` 成员方法**（4个重载）：
   - `write_substr(lo, hi, const char* src)` — 从C字符串赋值
   - `write_substr(lo, hi, const char* src, size_t src_len)` — 从定长C字符串赋值
   - `write_substr(lo, hi, const fstring<M>& other)` — 从fstring赋值
   - `write_substr(lo, hi, char c)` — 从单个字符赋值
   - `write_substr(lo, hi, const std::string& s)` — 从std::string赋值

   Fortran语义：将字符串复制到指定子串范围 `lo..hi`（1-based，包含）。如果源字符串比范围短，剩余位置用空格填充。

### 代码生成器修改 (`generator.py`)

2. **检测CHARACTER子串赋值目标**：在 `_emit_assignment` 方法开头，检查赋值目标是否为CHARACTER变量的ArrayRef且索引为范围 `[lo, hi]`。如果是，使用 `target.write_substr(lo, hi, value)` 代替普通赋值。

### 测试基础设施修改

3. **Fortran编译器添加 `-finit-character=32`**：在 `test/CMakeLists.txt` 中添加该标志，使gfortran将未初始化的CHARACTER变量初始化为空格（ASCII 32），与C++运行时保持一致。

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/runtime/fortran_string.h` | 新增5个 `write_substr` 重载方法 |
| `deepf2c/codegen/generator.py` | `_emit_assignment` 新增CHARACTER子串赋值检测 |
| `test/CMakeLists.txt` | FORT_FLAGS添加 `-finit-character=32` |

## 影响

- **新增PASS**: `test/slice2.f`（原C++编译失败）
- **新增PASS**: `test/string_assign_to_slice.f`（原C++编译失败，子串赋值目标修复使其也受益）
- **风险**: 低 — `write_substr` 是新增方法，不影响现有逻辑；`-finit-character=32` 仅影响未初始化的CHARACTER变量，不影响初始化的变量
- **回归验证**: 6个相关测试全部PASS，包括 `character_assign`、`character_assign_star2`、`pass_int_for_char`、`string_common_dims`
