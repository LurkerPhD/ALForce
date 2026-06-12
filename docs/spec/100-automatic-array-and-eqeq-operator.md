# automatic_array: 自动数组 + `==` 运算符解析修复

## 问题描述

测试用例 `test/automatic_array.f90` 在转换阶段失败。该测试包含两个特性：

1. 自动数组（local arrays sized by dummy arguments），如 `real :: work(n)` 和 `real :: temp(m, n)`
2. Fortran 90 风格的 `==` 比较运算符（`if (i == j) then`）

Fortran 代码：

```fortran
module auto_mod
  implicit none
contains
  subroutine smooth(arr, n)
    integer, intent(in) :: n
    real, intent(inout) :: arr(n)
    real :: work(n)        ! 自动数组
    integer :: i
    do i=1,n
      work(i) = arr(i)
    enddo
    do i=2,n-1
      arr(i) = (work(i-1) + work(i) + work(i+1)) / 3.0
    enddo
  end subroutine smooth

  subroutine fill_identity(mat, m, n)
    integer, intent(in) :: m, n
    real, intent(out) :: mat(m, n)
    real :: temp(m, n)       ! 自动数组
    integer :: i, j
    do j=1,n
      do i=1,m
        if (i == j) then
          temp(i,j) = 1.0
        else
          temp(i,j) = 0.0
        endif
      enddo
    enddo
    mat = temp               ! 数组整体赋值
  end subroutine fill_identity
end module auto_mod
```

## 问题定位

有两个独立的问题：

### 问题 1：词法分析器不认识 `==` 运算符

**文件**: `deepf2c/lexer/lexer.py` 第 438～450 行

词法分析器在处理多字符运算符（`**`、`//`、`/=`、`<=`、`>=`）时，缺少对 `==` 的判断。导致 `i == j` 被分解为两个独立的 `=` OPERATOR 标记，而不是一个 `==` OPERATOR 标记。

其后果是表达式解析器在遇到第二个 `=` 时无法将其识别为有效的表达式元素，最终报错 `Expected DELIMITER at line 31, col 8: '='`。

### 问题 2：代码生成器对符号化维度的 `total` 计算错误

**文件**: `deepf2c/codegen/generator.py` 第 4150～4161 行

数组整体赋值（`mat = temp`）中，需要计算目标数组的总元素数来确定 `std::copy` 的复制范围。对于 `real :: mat(m, n)` 这样维度为符号变量（`m`、`n`）的数组，原有的 `total` 计算公式将非数值型维度值视为 `1`，导致 `std::copy` 只复制 1 个元素而非 `m * n` 个元素。

## 修改方案

### 修复 1：词法分析器 — 添加 `==` 多字符运算符

在 `deepf2c/lexer/lexer.py` 中，`>=` 检查和单字符 `=` 回退之间添加 `==` 判断：

```python
if c == "=" and i + 1 < len(text) and text[i + 1] == "=":  # ==
    self.tokens.append(Token(TokenKind.OPERATOR, "==", line, col, self.source_file))
    i += 2
    continue
```

### 修复 2：代码生成器 — 符号维度 total 表达式计算

修改 `deepf2c/codegen/generator.py` 中数组赋值部分的 `total` 计算逻辑。将 `total` 从 `int` 类型改为字符串表达式。对于符号名称（如 `m`、`n`），使用其小写名直接参与乘积表达式：

```python
# 原代码（有问题的）：
sz = int(d[0]) if isinstance(d[0], (int, str)) and str(d[0]).lstrip('-').isdigit() else 1
total *= sz

# 新代码：
val = d[0]
if isinstance(val, int):
    total_parts.append(str(val))
elif isinstance(val, str) and str(val).lstrip('-').isdigit():
    total_parts.append(str(int(val)))
else:
    total_parts.append(str(val).lower())
total_expr = " * ".join(total_parts) if total_parts else "1"
```

## 影响范围

- **词法分析器**：所有使用 `==` 运算符的 Fortran 90+ 代码现在都可以正确解析
- **代码生成器**：所有包含符号化维度的数组整体赋值（`a = b`，其中 `a`、`b` 的维度包含变量名）都能正确计算复制范围

## 修改的文件

| 文件 | 修改内容 |
|------|---------|
| `deepf2c/lexer/lexer.py` | 添加 `==` 多字符运算符识别 |
| `deepf2c/codegen/generator.py` | 修复符号化维度的 total 表达式计算 |

## 测试状态

- `test/automatic_array.f90`: PASS
- `test/loop_do1.f`: 原先因 `==` 问题被标记为 `build` 失败，可能受到影响（需验证）
- 其它使用 `==` 的测试用例（`exit_cycle_named.f90`、`forall_construct.f90` 等）可能也因此受益
