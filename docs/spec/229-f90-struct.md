# f90_struct: 支持 TYPE 定义中含 POINTER 成员的派生类型

## 问题描述

测试用例 `test/f90_struct.f` 定义了一个包含 POINTER 数组成员的派生类型：

```fortran
type :: vector
   integer :: n = 0
   real, pointer :: data(:) => null()
end type vector
```

该程序使用 `allocate`/`deallocate` 管理指针成员的内存，使用数组构造器 `[...]` 赋值，并使用 `associated()` 判断指针是否关联。

预期行为：
- 生成 C++ 结构体用 `f2c::ptr_array` 封装指针数组成员
- `allocate`/`deallocate` 正确转换成员访问的 `%` 为 `.`
- `associated()` 正确判断指针关联状态
- 数组构造器正确赋值
- 输出与 ifort 一致

但存在多个问题导致 C++ 编译失败和输出不一致。

## 问题分析及修改

### 问题一：TypeMember 缺少 is_pointer 字段

#### 问题定位

`deepf2c/ast_nodes.py` 中 `TypeMember` 类没有记录成员是否为 `POINTER` 的属性。

#### 修复

在 `TypeMember` 中添加 `is_pointer: bool = False` 字段。

### 问题二：解析器未将 POINTER 属性传递到 TypeMember

#### 问题定位

`deepf2c/parser/parser.py` 的 `parse_type_block()` 方法调用 `parse_declaration()` 获取声明信息，但只提取了 `var_type`, `kind`, `dimension` 等字段，未检查 `Declaration.attributes` 中是否包含 `"POINTER"`。

#### 修复

在 `parse_type_block()` 中，从 `mem_decl.attributes` 提取 `"POINTER"` 并传递给 `TypeMember.is_pointer`。

### 问题三：代码生成器未处理指针数组成员

#### 问题定位

`deepf2c/codegen/generator.py` 中 `_emit_type_declaration()` 和 `_generate_header()` 处理结构体成员时，未检查 `is_pointer`，导致指针数组成员被生成为无效的 `data[:]` 语法。

#### 修复

在成员循环中添加 `is_pointer` 检查：当成员为指针且带有维度时，生成 `f2c::ptr_array<ctype>` 类型，跳过数组维度字符串和初始值。

### 问题四：Allocate/Deallocate 中的 `%` 未转换为 `.`

#### 问题定位

解析器将 `v%data` 以字面字符串 `"v%DATA"` 存储在 `Allocate.allocations[].name` 和 `Deallocate.allocations[]` 中。代码生成器直接原样输出，导致 `v%data.resize()` 等无效 C++ 语法。

#### 修复

- `_emit_allocate()`: 将 `alloc.get("name","").lower().replace("%", ".")`
- `_emit_deallocate()`: 使用 `.replace("%", ".")`，且对于包含 `%` 的名称调用 `.deallocate()` 而非 `.clear()` + `.shrink_to_fit()`

### 问题五：MemberAccess 目标下数组构造器类型错误

#### 问题定位

当赋值目标为 `MemberAccess`（如 `v.data`）时，`tgt_key = target.get("name", "")` 返回空字符串。随后 `_get_implicit_type({"body": []}, "")` 因 Python 中 `"" in "ijklmn"` 为 `True` 而返回 `f2c_integer`，而非正确的 `f2c_real`。

#### 修复

1. `_get_implicit_type()`: 修复空字符串检查，使用 `vname and vname[0]` 避免 `"" in 'ijklmn'`。
2. 数组构造器赋值：当 `tgt_key` 为空时，从构造器值的 `lit_type` 推断元素类型。

### 问题六：运行时格式化列宽不匹配

#### 问题定位

`deepf2c/runtime/write.h` 中 `col_pos` 跟踪使用了 `ftell(fp)`（绝对文件位置），但字符串和变长类型的列位置应为当前行的列位置。这导致列表格式化输出时换行位置不匹配 ifort。

#### 修复

- 对于 strings/char/fstring，计算列位置时扫描字符串内容寻找最后一个换行符，而非使用 ftell
- 调整 `f2c_real`/`f2c_double` 的 `col_pos` 增量和 `est` 估计值从 26 改为 25，匹配 ifort -r8 的实际字段宽度

## 影响范围

- `deepf2c/ast_nodes.py`: TypeMember 增加 `is_pointer` 字段
- `deepf2c/parser/parser.py`: parse_type_block 传递 POINTER 属性
- `deepf2c/codegen/generator.py`: 多处修改（成员发射、allocate/deallocate、数组构造器、隐式类型推断）
- `deepf2c/runtime/write.h`: col_pos 跟踪逻辑和字段宽度调整

## 状态

- [x] f90_struct PASS (ifort)
