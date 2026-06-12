# `pointer_target.f90` — Fortran 90 POINTER / TARGET 支持

## 问题描述

`test/pointer_target.f90` 使用了 Fortran 90 的 `POINTER` 和 `TARGET` 属性，包括：
- 标量 POINTER 变量 (`real, pointer :: p`)
- 标量 TARGET 变量 (`real, target :: a`)
- 数组 POINTER 变量 (`real, pointer :: parr(:)`)
- 指针赋值 (`=>`)
- `ASSOCIATED()` 内蕴函数
- `NULLIFY()` 语句
- 将 POINTER 变量传递给子例程（可在子例程中重新指向）

原 pipeline 解析成功但 C++ 编译失败：`f2c_real` 不支持 `.assign()` 方法，且 `associated()` 无匹配重载。

## 修改方案

涉及以下修改：

### 1. Parser (`parser.py`)
- 移除 `parse_primary()` 中 `ArrayConstructor` 的本地 import（已在模块级别导入），修复 `UnboundLocalError` 解析错误

### 2. Runtime (`runtime/intrinsics.h`)
- 添加 `associated(T*)` — 标量指针关联性检查（`ptr != nullptr`）
- 添加 `associated(T*, T&)` — 带目标比较的关联性检查（`ptr == &target`）

### 3. Code Generator (`codegen/generator.py`)

#### 变量追踪
- 新增 `_pointer_vars` 和 `_target_vars` 集合，在构造函数和每个作用域入口处初始化

#### `_merge_declarations()`
- 保留声明的 `attributes` 字段（POINTER/TARGET），防止合并时丢失
- 将 attributes 加入分组 key，确保不同属性的变量分开发射

#### `_emit_declaration()`
- 检测 POINTER 属性的标量变量，发射为 `f2c_real* name = nullptr;`
- 注册 `_local_var_types[name] = "f2c_real*"`
- 放入 `_pointer_vars` 供后续引用

#### `_emit_subroutine()`
- 扫描声明时收集 POINTER 参数名 (`param_pointer_vars`)
- POINTER 参数发射为 `ptype*& name = *static_cast<ptype**>(_p_name);`（双重指针，允许子例程中重新指向）

#### `_emit_pointer_assignment()`
- 标量 POINTER 指向非 POINTER 目标：`p = &a;`
- 标量 POINTER 指向 POINTER 变量：`tmp = p1;`（指针值拷贝）
- 数组 POINTER 的数组段赋值：`parr.assign(&arr[offset], &arr[offset] + count);`

#### `_emit_nullify()`
- 标量 POINTER：`p = nullptr;`
- 数组 POINTER：`.clear(); .shrink_to_fit();`（不变）

#### `_expr_str()`
- 标量 POINTER 标识符自动解引用：`p` → `*p`
- `ASSOCIATED` 内蕴函数的参数特例：保留指针值，不解引用

#### `_emit_statement()`
- 添加 `NullifyStmt` 分支，确保 `NULLIFY` 语句被发射

#### `_emit_call()`
- 标量 POINTER 参数传递地址：`&p`（传给子例程的 `f2c_real**`）

### 4. 文件变更清单

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | Bug fix: 移除本地 import |
| `deepf2c/runtime/intrinsics.h` | 新增: `associated()` 重载 |
| `deepf2c/codegen/generator.py` | 新增 POINTER/TARGET 全程支持 |

## 影响范围

- 新增支持 Fortran 90 POINTER/TARGET 的基本语义
- 涉及标量和数组 POINTER 的声明、赋值、传递、关联性检查
- 不影响已有测试案例的编译与输出

## 后续工作

- 进一步支持 POINTER 数组段的引用语义（当前通过 std::vector 拷贝实现）
- 添加 TARGET 属性在表达式中的优化提示
