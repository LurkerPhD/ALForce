# Lowering 层（`src/lowering/`）

`src/lowering/` 负责将经过密封与验证的 `BoundProgram`（`src/hir/bound_program.py`）降级为完全与 Fortran 无关的 `CppTranslationUnit`（CppIR）。Pass 14（`BoundLoweringPass`，定义于 [`src/passes/bound_lowering.py`](../../src/passes/bound_lowering.py)）是唯一从 `passes` 调度 `lowering` 的入口；`lowering` 严禁反向导入 `passes`（由 `import-linter` 契约强制保证）。

## 总体数据流

```
BoundProgram (sealed & validated)
  │
  ▼  BoundLoweringPass (src/passes/bound_lowering.py)
  ├─▶ bound_unit.py      翻译单元与模块/子模块头尾、extern "C" / F2C_ABI_MODULE 导出
  ├─▶ bound_proc.py      过程签名、void* 槽位展开（含 f2c::view / farrs_view / 描述符）
  ├─▶ bound_stmt.py      可执行语句分发
  │     ├─ _stmt_decls.py       局部声明、DATA/SAVE、COMMON/EQUIVALENCE 别名绑定
  │     ├─ _stmt_constructs.py  控制流（IF/SELECT/DO/WHERE/FORALL/ASSOCIATE/BLOCK）
  │     ├─ _stmt_alloc_ptr.py   ALLOCATE/DEALLOCATE/NULLIFY/指针赋值与多态终结
  │     └─ _stmt_storage.py     I/O 降级与数组存储/临时缓冲辅助
  ├─▶ bound_call.py      过程与内建函数调用降级
  │     ├─ _call_slot.py        实参槽位、可选参数、关键字/类型转换配对
  │     ├─ _call_elemental.py   ELEMENTAL 循环/广播展开
  │     ├─ _call_user_func.py   用户函数/TBP/过程指针分发与返回值临时量
  │     └─ _call_fwd.py         外部过程/模块过程前向声明收集
  ├─▶ bound_expr.py      表达式、左值、Derived Type 成员与切片索引
  ├─▶ bound_array.py     数组构造器、隐式 DO、数组形状与切片描述符
  ├─▶ bound_guards.py    条件宏分支（#if/#else）守卫表达式构造
  ├─▶ bound_omp.py       OpenMP 指令降级
  ├─▶ bound_final.py     过程退出清理、INTENT(OUT) 重置与局部终结
  └─▶ bound_context.py   不可变/有界降级上下文（BoundLoweringContext）
  │
  ▼
CppTranslationUnit (CppIR)
```

## 核心设计约束

1. **只读消费 `BoundProgram`**：Lowering 不得修改 HIR 或重新求解语义；所有类型、存储绑定（`StoragePlan`）、调用分发（`CallPlan`）、I/O 计划（`IOPlan`）与符号导出名（`ExportPlan`）均直接读取已验证记录。
2. **分支守卫感知（Branch-Aware Guards）**：同一实体在不同预处理器分支下拥有不同的 `GuardedValue` 备选时，[`bound_guards.py`](../../src/lowering/bound_guards.py) 将 `GuardID` 转为 `CppPreprocessorChoice` / `#if` 条件块，保证所有合法编译配置在同一输出单元内成立。
3. **结构化 CppIR 与 ABI 权威单一来源**：
   - 运行时名称与类型拼写统一通过 `src/abi/names.py`、`src/abi/types.py`、`src/type_mapping.py` 获取，禁止在 `lowering/` 中手写 `"f2c::..."` 字符串或 `.render()` 表达式拼接。
   - 类型转换、下标与间接调用使用 `CppStaticCast`、`CppConstCast`、`CppReinterpretCast`、`CppSubscript`、`CppIndirectCall` 等结构化 CppIR 节点。
   - 运行时可变维度的数组哑元统一经 `f2c::view<T>` / `f2c::view_lb<T>` 绑定，静态常量形状保持 `f2c::array<T, N, f2c::ext<...>>`（`farrs_view`）零开销路径，虚参 C 指针保持 `BIND(C)` 显式转换路径。

## 与相关模块的边界

- **输入**：`BoundProgram` + `GuardArena`（参见 [passes-phase4-6.md](passes-phase4-6.md)）。
- **输出**：`CppTranslationUnit`（参见 [cpp-ir.md](cpp-ir.md) 与 [codegen.md](../reference/codegen.md)）。
- **ABI 规则**：由 `src/abi/` 决定参数槽位与名称修饰（参见 [abi.md](abi.md)）。
