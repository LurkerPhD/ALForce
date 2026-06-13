# fix: character_assign_star1 — CHARACTER*(*) 和 CHARACTER(LEN=*) 假设长度形参支持

## 问题描述

测试用例 `test/character_assign_star1.f`（固定格式）和 `test/character_assign_star1_f90.f`（自由格式）使用 CHARACTER 假设长度形参（`CHARACTER*(*)` 和 `CHARACTER(LEN=*)`）的函数参数传递：

```fortran
function print_str(str1, str2)
    integer print_str
    CHARACTER *(*) str1        ! 固定格式: CHARACTER*(*)
    CHARACTER str2*(*)         ! 固定格式: CHARACTER name*(*)
    print_str = 68
    WRITE(*,*) str1
    WRITE(*,*) str2
end

PROGRAM main
    CHARACTER*5 strr
    CHARACTER strr2*4
    integer res
    strr = "Hello"
    strr2 = "Word"
    res = print_str(strr, strr2)
END
```

两个用例都涉及 CHARACTER 假设长度形参的传参和输出：
- `CHARACTER *(*) name` — 星号在类型和变量之间
- `CHARACTER name*(*)` — 星号在变量名后
- `CHARACTER(LEN=*) name` — 自由格式的 LEN= 语法

## 问题定位

### character_assign_star1.f（固定格式）

`CHARACTER*(*)` 语法在之前 `character_assign_star2` 的开发迭代中已支持。解析器将 `CHARACTER*(*)` 识别为假设长度（`length = -1`），代码生成器生成 `f2c::fstring_view` 并正确传递隐藏长度参数。该用例无需额外修改。

### character_assign_star1_f90.f（自由格式）

`CHARACTER(LEN=*)` 语法在解析器中没有被正确处理。当解析器进入 CHARACTER 的 `(...)` 分支（`deepf2c/parser/parser.py` 约第 1530 行）后，对于 `CHARACTER(LEN=*)`：

1. 解析到 `LEN` → `spec_name = "LEN"`
2. 解析到 `=` → 跳过
3. 解析到 `*`（OPERATOR）→ 进入 `else` 分支，`val = 0`

结果 `char_len = 0`，`length = 0`，导致代码生成器将其视为 `CHARACTER*0`（实际表现为 `CHARACTER*1`）。生成的 C++ 代码中，形参被声明为 `f2c::fstring<1>` 而不是 `f2c::fstring_view`，且没有传递隐藏长度参数。最终输出只打印了每个字符串的第一个字符。

## 修改方案

### `deepf2c/parser/parser.py`

在 CHARACTER 的 `LEN=...` 值解析部分，增加对 `*` 运算符的处理，将其识别为假设长度：

```python
# 原代码：
if self.peek().kind == TokenKind.INTEGER_LIT:
    val = int(self.advance().value)
elif self.peek().kind == TokenKind.IDENTIFIER:
    ...
else:
    val = 0

# 修改后：
if self.peek().kind == TokenKind.INTEGER_LIT:
    val = int(self.advance().value)
elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == '*':
    self.advance()  # consume *
    val = -1  # assumed length: LEN=*
elif self.peek().kind == TokenKind.IDENTIFIER:
    ...
else:
    val = 0
```

当 `char_len = -1` 时，代码生成器正确识别为假设长度，生成 `f2c::fstring_view` 并传递隐藏长度参数。

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/parser/parser.py` | CHARACTER `LEN=*` 解析分支增加 OPERATOR `*` 处理，val = -1 表示假设长度 |

## 生成的 C++ 代码

```cpp
// character_assign_star1.cpp — CHARACTER*(*)
extern "C" f2c_integer print_str_(void* _p_str1, void* _p_str2,
    f2c_integer _f2c_len_str1, f2c_integer _f2c_len_str2) {
    f2c::fstring_view str1(static_cast<char*>(_p_str1), _f2c_len_str1);
    f2c::fstring_view str2(static_cast<char*>(_p_str2), _f2c_len_str2);
    ...
    f2c::write(6), str1;
    f2c::write(6), str2;
}

int main(int argc, char** argv) {
    f2c::fstring<5> strr = {};
    f2c::fstring<4> strr2 = {};
    ...
    res = F2C_ABI_PROC(print_str)(&strr, &strr2,
        strr.capacity(), strr2.capacity());
}
```

## 影响范围

- 仅影响包含 `CHARACTER(LEN=*)` 自由格式语法声明的假设长度形参
- `CHARACTER*(*)` 固定格式语法不受影响（已有支持）
- 回归验证：`character_assign`、`character_assign_star2`、`character_function`、`character_function_2`、`character_1_array_passing` 均保持 PASS

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean character_assign_star1 character_assign_star1_f90
...
[1/2] PASS character_assign_star1
[2/2] PASS character_assign_star1_f90
```

- ✅ `character_assign_star1` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓），ifort 下通过，gfortran 下因编译器限制留黑名单
- ✅ `character_assign_star1_f90` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓），ifort 下通过，gfortran 下因编译器限制留黑名单
