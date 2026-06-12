# f90_pointer_nullify: Fortran NULLIFY + => pointer assignment

## 问题描述

`test/f90_pointer_nullify.f` 测试 Fortran 指针的 `=>` 关联和 `NULLIFY` 操作。Fortran 中：

```fortran
real, pointer :: p(:)
p => a          ! 指针 p 指向数组 a
nullify(p)      ! 断开关联
associated(p)   ! 返回 .false.
```

之前该案例标记为 C++ 编译失败，表现为：

1. `p => a` 被解析为 `Assignment(target=p, value=None)`，生成 `p = 0;` → `std::vector` 不能赋值整数
2. `nullify(p)` 被解析为 `ArrayRef(name="NULLIFY", indices=["p"])`，在 `_emit_statement` 中无对应处理

## 修复方法

### 1. 解析器：`=>` 指针赋值

在 `parse_assignment_or_call()` 中，当 `=` 后紧跟 `>` 时，识别为 `=>` 指针赋值并生成 `PointerAssignment` 节点，而非普通赋值。

### 2. 解析器：`NULLIFY` 语句

- 将 `"NULLIFY"` 加入已知关键字列表，避免落入 `parse_assignment_or_call()` 分支
- 新增 `parse_nullify()` 方法，解析 `NULLIFY(ptr)` 并生成 `NullifyStmt` 节点

### 3. AST 节点

- 新增 `NullifyStmt` 节点类型 (`NodeType.NULLIFY`)
- 新增 `PointerAssignment` 节点类型（复用 `NodeType.ASSIGNMENT`）

### 4. 代码生成

- `PointerAssignment`：从目标数组（`a`）拷贝所有元素到指针向量（`p`）：`p.assign(&a[0], &a[0] + N);`
- `NullifyStmt`：清空指针向量：`p.clear(); p.shrink_to_fit();`

## 涉及文件

- `deepf2c/ast_nodes.py` — 新增 `NullifyStmt` 和 `PointerAssignment` dataclass
- `deepf2c/parser/parser.py` — `=>` 指针赋值识别 + `NULLIFY` 关键字解析
- `deepf2c/codegen/generator.py` — `_emit_pointer_assignment` 和 `_emit_nullify` 方法
- `deepf2c/runtime/intrinsics.h` — 已有 `f2c::associated()` 支持

## 测试结果

```
Phase 5: Run & compare (1 tests)
    [1/1] PASS f90_pointer_nullify
```

## 影响

- PROGRESS.md: `❌ C++编译失败` 减少 1 → 73；`✅ 已完成 (PASS)` 增加 1 → 266
