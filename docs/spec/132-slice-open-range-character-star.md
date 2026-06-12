# slice_open_range.f — CHARACTER*(*) 子串开放范围支持

## 问题

`test/slice_open_range.f` 包含一个 `CHARACTER*(*)`（假定长度）参数的子串操作，使用开放范围语法（如 `datbuf(j:)`、`datbuf(:7)`、`datbuf(7:)`）：

```fortran
SUBROUTINE MSGPOP2(DATBUF)
implicit none
character*(*) datbuf
integer j
j = 2
print*, index( datbuf(j:), '|' )
print*, datbuf(:7), '|'
print*, datbuf(7:), '|'
```

生成的C++代码存在三个问题：

1. **解析器 `character*(*)` 识别错误**：`character*(*)` 语法中的第二颗 `*` 后紧随 `)`（无变量名），解析器未将该情况识别为假定长度，导致 `char_len` 被设为 `0` 而非 `-1`。

2. **字符串字面量长度计算只处理单引号**：Fortran 允许用双引号或单引号界定字符串字面量。`str_len` 计算只对单引号做 `len-2`，双引号字符串（如 `"hello world! | blabla"`）的长度被错误计算为包括引号字符的总长。

3. **`fstring_view` 缺少子串和 `index` 支持**：`CHARACTER*(*)` 参数被正确映射为 `f2c::fstring_view`，但该类缺少 `substr()`、`substr_from()` 方法，且 `index()` 函数族没有接受 `std::string`（子串返回值）或 `fstring_view` 的重载。

## 修复方案

### 解析器修改 (`parser.py`)

1. **修复 `character*(*)` 识别**：当解析 `character*(*)` 且 `*` 后紧跟 `)` 时，将长度设为 `-1`（假定长度标记）。

### 代码生成器修改 (`generator.py`)

2. **修复字符串长度计算**：`_emit_call` 中 `CHARACTER` 字面量的 `str_len` 计算同时处理单引号和双引号界定符。

### 运行时修改 (`fortran_string.h`)

3. **为 `fstring_view` 添加子串方法**：添加 `substr(i, j)`、`substr_from(i)` 和 `operator()`。

4. **添加 `index()` 重载**：添加接受 `std::string` + `const char*`、`std::string` + `char`、以及 `fstring_view` + `const char*` 的重载，使子串结果可以直接传递给 `index()`。

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/parser/parser.py` | `character*(*)` 解析增加 `)` 紧跟 `*` 的情况 |
| `deepf2c/codegen/generator.py` | `CHARACTER` 字面量 `str_len` 支持双引号界定符 |
| `deepf2c/runtime/fortran_string.h` | `fstring_view` 新增 `substr`/`substr_from`/`operator()`；新增 `index()` 的 `std::string`/`fstring_view` 重载 |

## 影响

- **新增PASS**: `test/slice_open_range.f`（原C++编译失败 → PASS）
- **风险**: 低 — 均为新增代码，不影响现有逻辑
- **回归验证**: 字符串字面量长度修复可能影响其他含双引号字符串的测试
