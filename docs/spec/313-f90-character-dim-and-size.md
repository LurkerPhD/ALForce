# fix: f90_character_dim_and_size — CHARACTER*N declaration with mixed array and scalar

## 问题描述

`test/f90_character_dim_and_size.f90` 在声明时混合定义 CHARACTER*N 数组和标量：

```fortran
program main
Character,save:: BULKNB_card(3)*2, BULKNB_cards*4

BULKNB_card = "ab"

BULKNB_cards = "1"

print*,BULKNB_card, BULKNB_cards

end
```

预期输出：
```
ababab1
```

### 错误原因

该案例在初始版本中即已通过，无需修复。支持原理：

1. **CHARACTER*N 数组声明**：`BULKNB_card(3)*2` 声明了一个包含 3 个元素的 CHARACTER*2 数组，解析器正确处理了 `(dim)*len` 语法生成 `f2c::fstring<2>[3]`。
2. **CHARACTER*N 标量声明**：`BULKNB_cards*4` 声明了一个 CHARACTER*4 标量，生成 `f2c::fstring<4>`。
3. **数组整体赋值**：`BULKNB_card = "ab"` 对所有元素赋相同值，代码生成使用 `std::fill` 方式，与 `f2c::fstring<2>` 的赋值兼容。
4. **列表导向输出**：`print*, BULKNB_card, BULKNB_cards` 生成带 implied-do 循环的数组输出，后跟标量输出。`rstrip()` 行尾比较抹去 CHARACTER 变量末尾的空格差异。

## 变更文件

无代码变更 — 该案例在现有 pipeline 下直接通过。

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean f90_character_dim_and_size
...
PASS f90_character_dim_and_size
```
