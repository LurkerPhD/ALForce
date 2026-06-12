# 100: CHARACTER*(*) 数组参量的子串引用

**测试**: `test/string_array.f` — 原分类: convert失败

## 问题描述

Fortran 代码:

```fortran
subroutine sub(strings)
  character*(*) strings(*)
  do i=1,2
    call foo(strings(i)(2:2))
  enddo
end

subroutine foo(a)
  character*(*) a
  print*, a
end

program prog
  character*3 strings(2)
  strings(1) = 'Abc'
  strings(2) = 'dEF'
  call sub(strings)
end
```

核心难点: `character*(*) strings(*)` 是**不定长字符数组参量**(assumed-size array of assumed-length character strings)。需要在ABI兼容的前提下正确生成数组元素访问和子串引用。

转化前的关键差异:
1. **`character*(*) name(*)`** 作为形参传入时以 `void*` + 隐蔽长度表示,每个元素的长度为隐蔽长度值
2. **`strings(i)(2:2)`** 表示: 取第 i 个字符串元素(在 `void*` 偏移 `(i-1)*elem_len` 处),再取其第2个字符的子串
3. 调用侧传递时: 对 `f2c::fstring<N> arr[M]` 类型的局部数组,需传 `arr[0].data()` 作为数据指针、`arr[0].capacity()` 作为元素长度

## 修改方案

### 1. `deepf2c/codegen/generator.py`

#### 1a. 新增 `_prescan_char_star_params()` 方法

在预扫描阶段提前收集所有子程序/函数的 `CHARACTER*(*)` 参数索引,确保在前面定义的子程序调用后面定义子程序时能正确传入隐蔽长度参数。

添加位置: `_emit_header_comment()` 之前。

#### 1b. 新增 `_char_star_array_params` 集合

标识哪些 `CHARACTER*(*)` 形参同时是数组(有维度声明如 `(*)`)。在 `__init__` 及每次函数发射开始时初始化。

#### 1c. 修改形参转型代码

对于 `character*(*) name(*)` 形式的形参,不再生成单一的 `f2c::fstring_view name(...)` 转型,改为:

```cpp
const char* _f2c_base_name = static_cast<const char*>(_p_name);
```

同时保留 `_f2c_len_name` 作为元素长度。

#### 1d. 修改 `_expr_str` 数组引用生成

对于 `name(i)` 形式的数组元素访问,当 `name` 是 `CHARACTER*(*)` 数组形参时,生成:

```cpp
f2c::fstring_view(_f2c_base_name + ((i)-1)*_f2c_len_name, _f2c_len_name)
```

取代原来的 `name[(i)-1]`(单个char索引)。

#### 1e. 修改调用侧隐蔽长度生成

在 `_emit_call` 和 `_expr_str` 的 FunctionCall 路径中:

- 转发 `CHARACTER*(*)` 数组形参: 传 `_f2c_base_name` + `_f2c_len_name`
- 传递局部 C 数组: 传 `name[0].data()` + `name[0].capacity()`
- 传递 `SubstringRef` 表达式: 存为 `auto` 临时变量,传 `.data()` + `.size()`

### 2. 修改文件

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/codegen/generator.py` | 新增 `_char_star_array_params` 集合 |
| | 新增 `_is_char_star_array_param()` 辅助方法 |
| | 新增 `_prescan_char_star_params()` 预扫描方法 |
| | 修改 `generate()` 预扫描阶段(调用预扫描) |
| | 修改形参转型代码(program lambda + subroutine两条路径) |
| | 修改 `_expr_str` 中 ArrayRef + FunctionCall 路径 |
| | 修改 `_emit_call` 中隐蔽长度传递逻辑 |
| `deepf2c/parser/parser.py` | 修改 `parse_primary()` 单参数路径,增加 `(start:end)` 子串检查 |

## 影响范围

- ✅ `test/string_array.f` — 通过(PASS)
- 无回归影响 — 修改仅针对 `CHARACTER*(*)` 数组形参的识别和特殊处理

## 状态

- [x] 解析: 修复 `parse_primary()` 中单参数子串引用 `name(arg)(start:end)` 的解析
- [x] 代码生成: 正确处理 `CHARACTER*(*)` 数组形参的转型和引用
- [x] 调用侧: 正确传递数组的数据指针+隐蔽长度
- [x] 输出对比: C++ 输出与 gfortran 输出一致
