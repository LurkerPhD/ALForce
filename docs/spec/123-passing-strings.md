# CHARACTER*(*) 假定长度字符串参数支持

## 问题描述

测试用例 `test/passing_strings.f` 是 C++ 编译失败的。生成的 C++ 代码将 `CHARACTER*(*)` 参数误识别为 `CHARACTER*1`（长度为1的定长字符串），导致：
- `LEN(str)` 返回值始终为 1（应为传入字符串的实际长度）
- 字符串截断，只保留第一个字符
- ABI 不兼容：缺少隐藏长度参数传递

### 复现步骤

```bash
python3 run.py --int8 --real8 --clean passing_strings
```

### 预期输出

```
2
Pq
3
rSt
[a ]
```

### 实际输出（修复前）

```
1
P
1
r
[a ]
```

## 根因分析

1. **解析器**: F77 风格的 `character str*(*)` 语法在变量级别解析时，`*(*)` 未正确处理，`char_len` 保持为 0。而 `CHARACTER*(*)` 的正确语义与裸 `CHARACTER`（等同于 `CHARACTER*1`）不同。

2. **代码生成**: 代码生成器无法区分 `char_len=0`（来自 `*(*)`）和缺少 `char_len`（来自裸 `CHARACTER`），因此总是将 `CHARACTER` 参数视为 `CHARACTER*1`。

3. **运行时**: 缺少 fstring_view 非占有视图类型来处理运行时长度未知的字符串。

## 修复方案

### 1. 解析器修复 (`parser.py`)

在 `character str*(*)` 的变量级解析中，增加对 `*(*)` 语法的处理：

```python
# 在 parser.py 的变量声明解析中
var_len = decl.length
if self.match(TokenKind.OPERATOR, "*"):
    self.advance()
    if self.peek().kind == TokenKind.INTEGER_LIT:
        var_len = int(self.advance().value)
    elif (self.peek().kind == TokenKind.DELIMITER and
          self.peek().value == "("):
        # CHARACTER*(*) assumed-length
        self.advance()  # consume (
        # ... 解析 ( * [name] ) 语法
        var_len = -1  # 标记为假定长度
```

### 2. 运行时新增 fstring_view (`fortran_string.h`)

新增 `f2c::fstring_view` 类，一个非占有视图类型，包装 `char*` + length：

```cpp
class fstring_view {
    const char* data_;
    size_t len_;
public:
    fstring_view(const char* data, size_t len);
    const char* data() const;
    size_t capacity() const;  // 返回实际长度
    size_t len() const;       // Fortran LEN() 语义
    size_t len_trim() const;  // 去除尾部空格
};
```

同时为 `fstring<N>` 添加 `operator=(const fstring_view&)`，支持从假定长度字符串到定长字符串的赋值。

### 3. 运行时 IO 支持 (`write.h`)

添加 `is_fstring<fstring_view>` 特化，使 IO 系统能正确处理 fstring_view 的输出。

### 4. 代码生成器修复 (`generator.py`)

#### 子程序参数处理

- `CHARACTER*(*)` 参数使用 `f2c::fstring_view` 而非 `std::string` 类型
- 在可见参数后添加隐藏的 `f2c_integer _f2c_len_<name>` 参数
- 将 `void*` 转换为 `fstring_view(static_cast<const char*>(_p_str), _f2c_len_str)`

#### 函数参数处理

同样的修改应用于函数路径。

#### 调用点处理

- 调用 `CHARACTER*(*)` 子程序时，传递原始数据指针 + 隐藏长度参数
- 对 `fstring<N>` 参数，传递 `&var` + `var.capacity()`
- 对字符字面量，创建临时 `fstring<1>` 并传递长度

#### 前向声明处理

在 .cpp 和 .h 文件中，为 `CHARACTER*(*)` 参数生成正确的前向声明，包含隐藏长度参数。

### 5. 修复后的生成代码

```cpp
// SUB1: 接收 void* + 隐藏长度参数
void SUB1(void* _p_str, f2c_integer _f2c_len_str) {
    f2c::fstring_view str(static_cast<const char*>(_p_str), _f2c_len_str);
    f2c::write(6, "(i1)"), str.capacity();  // LEN(str) = 隐藏长度
    f2c::write(6, "(a)"), str;              // 完整字符串输出
}

// SUB2: 同样处理
void SUB2(void* _p_small, f2c_integer _f2c_len_small) {
    f2c::fstring_view small(static_cast<const char*>(_p_small), _f2c_len_small);
    f2c::fstring<2> big = {};
    big = small;  // fstring_view → fstring<2> 赋值
    f2c::write(6, "(3a)"), '[', big, ']';
}

// main: 传递隐藏长度参数
SUB1(&str2, str2.capacity());  // LEN = 2
SUB1(&str3, str3.capacity());  // LEN = 3
SUB2(&_f2c_arg_1, 1);         // LEN = 1
```

## 影响范围

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修复 - 新增 `*(*)` 解析 |
| `deepf2c/runtime/fortran_string.h` | 新增 - `fstring_view` 类 + `operator=` |
| `deepf2c/runtime/write.h` | 修复 - 添加 `is_fstring<fstring_view>` |
| `deepf2c/codegen/generator.py` | 修复 - 参数/调用/前向声明处理 |

## 验证

```bash
python3 run.py --int8 --real8 --clean passing_strings
# Phase 1-5: ALL PASS
```

## 状态

- ✅ `passing_strings` - PASS
