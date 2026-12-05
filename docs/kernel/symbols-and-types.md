# ALForce 内核设计文档 — 符号表 / 类型系统 / 名字修饰 / 内建映射

> **架构已更新**：当前主线已移除旧 `src/symbol_table.py`（`ScopedSymbolTable`）与 `src/param_expr.py`，符号表、声明、隐式类型与常量求值由 branch-aware 管线的 `SemanticBuilder` / `BoundProgram`（`src/hir/semantic_builder.py`、`src/passes/scope_collect.py`、`src/passes/declaration_collect.py`、`src/passes/implicit_entity.py`、`src/passes/solve_const.py`、`src/passes/solve_array_const.py`）承担；`src/type_mapping.py` 与 `src/kind_defaults.py` 仍为现行权威模块。下文 §1 / §7 的旧模块行号仅作历史参考。

> 读者假定：**完全不了解本项目**。
> 纪律：本文所有事实来自**代码本身**（类型定义、函数体、分支、常量表、字面量表）。
> docstring / 注释仅用于定位，不作为事实依据；凡只能靠注释支撑的结论标注「注释云云，代码未证实」；
> 代码与注释矛盾时以代码为准并显式标注。每条论断附 `相对路径:行号`。
> 无法从代码确定处写 `待确认`。

本文覆盖的文件：

| 文件 | 行数 | 角色 |
|---|---|---|
| `src/symbol_table.py` | 538 | 程序单元作用域符号表 |
| `src/hir/nodes.py` | — | `HirSymbol` / `HirUnit` / `HirDim` 定义 |
| `src/ast_nodes.py` | — | `FortranType` 及其子类 |
| `src/cpp_ir/cpp_types.py` | 443 | C++ 侧类型 IR 节点 |
| `src/type_mapping.py` | 1160 | Fortran 类型 → C++ 类型 唯一权威 |
| `src/kind_defaults.py` | 77 | Fortran 标准默认 kind 常量 |
| `src/hir/implicit.py` | 122 | 隐式类型（首字母）规则唯一权威 |
| `src/abi/target.py` | 513 | ABI 目标描述符（名字修饰真权威） |
| `src/abi/mangle.py` | 85 | 向后兼容薄封装 |
| `src/abi/names.py` | 213 | C++ 运行时类型名常量 |
| `src/abi/types.py` | 59 | `CppType` → C++ 源码串 |
| `src/abi/arg_classes.py` | 80 | 参数 ABI 类别词表 |
| `src/param_expr.py` | 638 | 编译期常量表达式求值/渲染 |
| `src/intrinsics.py` | 755 | Fortran 内建 → C++ 运行时映射表 |
| `src/io_specifiers.py` | 85 | I/O 说明符词表 |
| `src/output_layout.py` | 180 | 输出目录布局（**非**类型/格式） |
| `src/runtime/common.h` | — | 运行时类型别名（`f2c_i4` … 的真实定义） |
| `src/runtime/abi_mangle.h` | 85 | 链接器符号修饰宏 |

---

## 1. 符号表 — `ScopedSymbolTable`

### 1.1 存储对象 `HirSymbol`（逐字段）

`src/hir/nodes.py:77-134`。全部字段（dataclass，全部有默认值）：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `name` | `str` | `""` | 小写 Fortran 名 |
| `cpp_name` | `str` | `""` | C++ 标识符（经 `safe_ident` 转义） |
| `cpp_type` | `Optional[CppType]` | `None` | 已解析的 C++ 类型 |
| `fortran_type` | `str` | `""` | 原始 Fortran 类型串 |
| `storage_class` | `str` | `""` | `"LOCAL"` / `"PARAM"` / `"COMMON"` / `"CRAY_POINTEE"`（注释云云；代码只读不写此处语义，实际由各 pass 赋值，未在本文件证实) |
| `is_parameter` | `bool` | `False` | PARAMETER 属性 |
| `is_save` | `bool` | `False` | SAVE 属性 |
| `is_common` | `bool` | `False` | COMMON 块成员 |
| `common_name` | `str` | `""` | COMMON 块名 |
| `common_offset` | `int` | `0` | 块内字节偏移 |
| `is_equivalence` | `bool` | `False` | EQUIVALENCE 共享存储 |
| `equiv_base` | `str` | `""` | EQUIVALENCE 别名基变量 |
| `equiv_offset` | `int` | `0` | 相对基变量字节偏移 |
| `is_external` | `bool` | `False` | EXTERNAL 属性 |
| `is_f90_pointer` | `bool` | `False` | F90 POINTER |
| `is_f90_target` | `bool` | `False` | F90 TARGET |
| `is_allocatable` | `bool` | `False` | ALLOCATABLE |
| `intent` | `str` | `""` | `"IN"` / `"OUT"` / `"INOUT"`（仅哑元） |
| `is_public` | `bool` | `False` | PUBLIC |
| `is_private` | `bool` | `False` | PRIVATE |
| `is_procedure` | `bool` | `False` | 该名是程序单元 / ENTRY（全局作用域） |
| `is_cray_pointee` | `bool` | `False` | Cray 指针的 pointee |
| `cray_pointer_name` | `str` | `""` | Cray 指针变量名 |
| `is_assumed_char` | `bool` | `False` | `CHARACTER*(*)` |
| `is_array` | `bool` | `False` | 数组 |
| `dimensions` | `List[HirDim]` | `[]` | 维度 |
| `is_dummy` | `bool` | `False` | 程序单元哑元 |
| `used_as_function` | `bool` | `False` | 在本单元内被当函数/子程序调用 |
| `used_as_variable` | `bool` | `False` | 在本单元内被当变量引用 |
| `is_stmt_func` | `bool` | `False` | 语句函数 `F(X)=...` |
| `stmt_func_params` | `List[str]` | `[]` | 语句函数哑元名 |
| `is_elemental` | `bool` | `False` | ELEMENTAL 函数 |
| `init_value` | `Optional[HirExpr]` | `None` | 初值表达式 |
| `init_value_str` | `str` | `""` | 已格式化 C++ 初值串 |

> `used_as_function` / `used_as_variable` 是「本单元内如何使用该名」的**符号属性**，
> 即 `AGENTS.md §5/§8` 里「不得用旁路集合重算」的权威落点（`nodes.py:120-126`）。

### 1.2 作用域结构

`ScopedSymbolTable.__init__`（`symbol_table.py:35-58`）持有：

| 字段 | 类型 | 说明 |
|---|---|---|
| `_scopes` | `List[Dict[str, HirSymbol]]` | 下标 0 = 全局作用域；其后每进入一个程序单元压入一个 dict（`symbol_table.py:36`） |
| `_scope_units` | `List[str]` | 与 `_scopes` 平行，记录每个作用域的单元名（`:37`） |
| `_unit_scope` | `Dict[Tuple[str,str], Dict[str,HirSymbol]]` | 键 = `(file_id, unit_name.lower())`（`:48`） |
| `_unit_name_keys` | `Dict[str, List[Tuple[str,str]]]` | 名 → 注册顺序的键列表（`:52`） |
| `_current_unit` | `Optional[Tuple[str,str]]` | 当前单元键（`:53`） |
| `_current_unit_name` | `Optional[str]` | 当前单元小写名（`:54`） |
| `_current_host_key` | `Optional[Tuple[str,str]]` | 当前 CONTAINS 子程序的直接宿主，**作用域键**（`:89`） |
| `_host_unit` | `Dict[Tuple[str,str], Tuple[str,str]]` | CONTAINS 子单元键 → 宿主键（`:101`） |
| `_intrinsics` | `Dict[str,HirSymbol]` | 内建名表，**不进入作用域 dict**（`:102`） |

**作用域编号**：scope 0 = 全局（跨单元实体：子程序/函数/ENTRY 名、COMMON 成员、
EXTERNAL、内建）；每个程序单元一个独立作用域（`:36`，`:94`）。

**键是什么**：**一律 `.lower()`**。插入 `declare_current` 用 `name.lower()`（`:375`），
`declare_global` 用 `name.lower()`（`:379`），`setdefault`/`update`/`pop` 亦如此
（`:465`，`:478`，`:483`）。查询 `lookup`/`lookup_global`/`lookup_flat` 同用小写键
（`:320`，`:348`，`:352`）。因此 **Fortran 大小写不敏感语义由键的小写化实现**。

**每单元作用域键不是名字，而是 `(file_id, unit_name.lower())`**（`:110`）。
理由在代码注释里给了实测案例（BLAS 14 个同名 `XERBLA` 跨文件共享声明导致
`CHARACTER*10` 被降为 `CHARACTER*32`）——注释云云；**代码事实是该键就是
`(file_id, unit_name.lower())`**（`:109-110`）。

**同一文件同名单元**会复用同一个 dict（`enter_scope` 已存在键时 append 同一 dict，
`:111-117`），即同文件 CONTAINS 同名子程序累积到一份声明表。

### 1.3 如何查

| 方法 | 行号 | 语义 |
|---|---|---|
| `lookup(name)` | `:289` | 当前单元作用域 →（CONTAINS）宿主链 → 全局；**排除「纯 COMMON 成员」**（`is_common and not is_procedure`，`:327`，`:331`）；无当前单元时返回原始全局作用域（`:335`） |
| `lookup_current(name)` | `:337` | 仅当前单元作用域 |
| `lookup_global(name)` | `:346` | 仅 scope 0 |
| `lookup_flat(name)` | `:350` | 全作用域合并视图（`reversed(self._scopes)`） |
| `lookup_in_unit(unit, name, file_id)` | `:254` | 指定单元的**自身**作用域，无宿主/全局回退 |
| `get(name, default)` | `:383` | dict 协议版 `lookup`；**无扁平回退**，找不返回 default |
| `__getitem__` | `:398` | 找不到抛 `KeyError` |
| `__contains__` | `:404` | `get(...) is not None` |
| `__iter__` | `:410` | 迭代合并视图的键 |
| `keys/values/items` | `:425-432` | 合并视图 |
| `items_global()` | `:434` | 仅 scope 0 |
| `items_each_scope()` | `:438` | 逐作用域 yield `(unit_name, name, sym)` |
| `items_each_scope_keyed()` | `:230` | 同上但键为 `(file_id, unit_name)` |
| `procedure_names()` | `:515` | 全局作用域中 `is_procedure` 的名字集合 |

**`get()` 与 docstring 矛盾**：模块/方法 docstring（`:10-14`，`:26-33`）称
`get()` 会「falls back to the merged (flat) view」，但实现（`:383-396`）先 `lookup()`
再直接返回 `default`，**没有扁平回退**。以代码为准。

### 1.4 如何插入 / 冲突处理

| 方法 | 行号 | 行为 |
|---|---|---|
| `declare_current(name, sym)` | `:373` | 写当前作用域 `[name.lower()]`；**同名直接覆盖** |
| `declare_global(name, sym)` | `:377` | 写 scope 0 |
| `__setitem__` | `:407` | = `declare_current` |
| `setdefault(name, default)` | `:452` | 已存在返回旧值；不存在且 `default is not None` 才写入；`default=None` 时**不写**（避免 None 值污染迭代，`:456-464`） |
| `update(*dicts, **kw)` | `:473` | 批量写当前作用域，键小写化 |
| `register_function(name)` | `:274` | 全局作用域：不存在则建 `HirSymbol(is_procedure=True)`；已存在则置 `is_procedure=True`（**合并，不覆盖**） |
| `pop(name, default)` | `:482` | 反向逐作用域删除 |
| `clear()` | `:492` | 只清 scope 0 |
| `copy()` | `:489` | 合并视图浅拷贝 |

冲突处理总则：**同名后写覆盖前写**（`:375` 等），唯一例外是 `register_function`
把 `is_procedure` 标记**合并**进已有符号（`:283-285`）。

### 1.5 宿主关联（CONTAINS）

- `unit_scope_key(unit)`：作用域键的**唯一构造点** `(file_id or "", unit_name.lower())`（`:38`）。
- `set_host(child_key, host_key)`：登记 `child→host`，**两端都是作用域键**
  `(file_id, unit_name)`。
- `host_chain(unit)`：从 `_current_host_key`（权威）或 `_host_unit` 回退，沿链上行，
  带去环守卫；返回**键**的列表。
- `host_chain_names(unit)`：`host_chain` 的名字投影，只给按名字键控自身表的读者
  （如 `external_module_use`）。
- `set_current_unit(unit, host_key, file_id)`：`file_id` 选具体单元；`host_key` 是
  「当前单元的直接宿主」，**权威高于** `_host_unit` 映射。
- `current_unit_context()` / `set_current_unit_context()`：保存/恢复**整个**
  当前单元上下文（单元键 + 宿主键）。只存键不够：同名子程序的键相同，宿主无法
  从记录反推（`gap_same_named_contains_host_member_type`）。
- `lookup_in_key(key, name)`：按**身份**查某单元自身作用域（无宿主/全局回退），
  是宿主链消费者的入口；`lookup_in_unit(name, …)` 保留给按源码名（模块名）查的
  调用点。

**为什么是键不是名字**：宿主关联是**单元身份**的函数（F2018 19.3）。一个文件里
两个宿主各有同名 CONTAINS 子程序时，子程序名与宿主名都不足以定位；宿主记录的
键（子程序的键）对两个同名子程序相同，值若是名字又会落到「第一个注册的同名
单元」——即另一个文件的宿主。

### 1.6 语义查询

| 方法 | 行号 | 依据 |
|---|---|---|
| `is_function(name)` | `:497` | 全局 `is_procedure` |
| `is_procedure(name)` | `:502` | 全局 `is_procedure or is_external` |
| `is_dummy_param(name)` | `:519` | 当前单元 `is_dummy` |
| `is_intrinsic(name)` | `:533` | `_intrinsics` 表（小写查） |
| `is_save(name)` | `:536` | `lookup()` 后 `is_save` |
| `current_scope_keys()` | `:529` | 当前（或全局）作用域键列表 |
| `current_unit_context()` / `set_current_unit_context()` | `:318` / `:336` | 保存/恢复当前单元**上下文**（单元键 + 宿主键；名字与键都不足以唯一确定宿主关联） |

### 1.7 内建预载

`_load_intrinsics`（`:62-74`）从 `src.intrinsics.INTRINSIC_NAMES` 取全部名，
小写为键，构造 `HirSymbol(name=low, cpp_name=runtime_name(name))`。
**刻意不放进作用域 dict**，以免 `f2c::abs` 之类运行时名泄漏进 `get()` 结果
（`:65-69`）——注释云云，代码事实是它只被 `is_intrinsic()` 消费。

---

## 2. Fortran 类型表示 / C++ 类型表示

### 2.1 `FortranType`（AST 侧）

`src/ast_nodes.py:158-171`：

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `base` | `str` | `""` | `INTEGER` / `REAL` / `DOUBLE PRECISION` / `COMPLEX` / `LOGICAL` / `CHARACTER` / `TYPE(name)` |
| `kind` | `int` | `0` | KIND 值（0 = 默认） |
| `length` | `int` | `0` | CHARACTER 长度 |
| `deferred` | `bool` | `False` | `CHARACTER(LEN=:)` |
| `is_array` | `bool` | `False` | 数组 |
| `dimensions` | `list` | `[]` | 维度规格 |

子类（`ast_nodes.py`）：

| 类 | 行号 | 额外字段 |
|---|---|---|
| `ScalarType` | `:242` | 无（`pass`） |
| `CharacterType` | `:248` | 无（长度在继承的 `length`） |
| `ArrayType` | `:258` | `element_type: FortranType`；`__post_init__` 强制 `is_array=True`（`:268-269`） |
| `DerivedType` | `:272` | `members: dict`（名 → `FortranType`） |

`FortranType.from_decl(var_type, kind, length, dimension=None, deferred=False)`
（`:211-239`）按 `var_type` 选择子类。`to_dict` / `from_dict`（`:173-209`）
带 `__type__` 判别器做 JSON 往返。

### 2.2 `CppType`（CppIR 侧）

`src/cpp_ir/cpp_types.py`。基类 `CppType`（`:19-21`，空 dataclass）。子类逐字段：

| 类 | 行号 | 字段 |
|---|---|---|
| `CppFundamentalType` | `:188-200` | `name: str`，`size: int = 4`；`__post_init__` 把 `name` 里的 `{w}` 用 `size` 替换 |
| `CppArrayType` | `:200-240` | `element_type`，`extents: List[str]`，`lower_bounds: List[str]`，`is_c_array: bool`，`is_assumed_size: bool`，`is_assumed_shape: bool`，`view_base: str`，`zero_init: bool`，`local_inline_storage: bool` |
| `CppStringType` | `:244-249` | `length: int = 1`，`deferred: bool = False` |
| `CppPointerType` | `:269-278` | `pointee_type`，`is_function: bool`，`signature: str` |
| `CppReferenceType` | `:283-292` | `pointee_type` |
| `CppTemplateType` | `:307-328` | `kind: str`，`name: str`；`__post_init__` 要求 kind/name 二者一致（`:319-328`） |
| `CppNamedType` | `:333-340` | `name: str`，`size: int = 0` |

模板 kind 常量：`KIND_COMMON_REF` / `KIND_PTR_ARRAY` / `KIND_SCALAR_PTR` /
`KIND_DESC_ARRAY`（`:301-304`）。

结构谓词（全部按 `t.name` 字符串判定，不靠 `isinstance` 之外的形状）：`is_void_cpp_type`
（`:23`），`is_char_cpp_type`（`:37`），`is_auto_cpp_type`（`:45`），`is_i8_cpp_type`（`:52`），
`is_integer_cpp_type`（`:64`，覆盖 `f2c_i1/2/4/8/16`），`is_float_cpp_type`（`:71`，
`f2c_r4/8/16`），`is_logical_cpp_type`（`:81`），`is_aliased_logical_cpp_type`（`:99`，
`f2c_l1/l2/l16`，因为其 C++ 存储与整数别名冲突），`is_complex_cpp_type`（`:105`，
`f2c_c8/16/32`），`is_numeric_fundamental_cpp_type`（`:117`），
`is_fortran_character_cpp_type`（`:252`），`collect_named_type_names`（`:343`）。

### 2.3 `cpp_type` 字符串是怎么算出来的

唯一权威：`src/abi/types.py:23` `type_to_string(t: CppType) -> str`。逐分支
（`abi/types.py:33-55`）：

| 输入 `CppType` | 输出 C++ 串 | 行号 |
|---|---|---|
| `CppFundamentalType` | `t.name`（`{w}` 已在构造期替换） | `:33-34` |
| `CppStringType`（`deferred=True`） | `fstring_dyn_type_name()` = `f2c::fstring_dyn` | `:36-37` |
| `CppStringType` | `fstring_type_name(t.length)` = `f2c::fstring<N>` | `:38` |
| `CppArrayType` | `arr_type_name(elem, len(extents), omit_rank=(rank==1))` = `f2c::array<elem>` 或 `f2c::array<elem, N>` | `:39-42` |
| `CppPointerType`（`is_function`） | `t.signature` | `:44-45` |
| `CppPointerType` | `"{pointee}*"` | `:46` |
| `CppReferenceType` | `"{pointee}&"` | `:47-48` |
| `CppTemplateType` | `t.name` | `:49-50` |
| `CppNamedType` | `t.name` | `:51-52` |
| 其它 | 抛 `PipelineError`（**拒绝**默认成 `f2c_integer`） | `:53-55` |

`emit_type = type_to_string` 为向后兼容别名（`:59`）。

`fstring_type_name`/`fstring_dyn_type_name`/`arr_type_name` 定义在 `type_mapping.py`
（`:515`，`:520`，`:556`），`abi/types.py` 延迟 import 以破环（`:30-32`）。

---

## 3. 类型映射表 — `src/type_mapping.py`

### 3.1 标志 `TypeMappingFlags`（`:29-40`）

| 字段 | 默认 | 含义 |
|---|---|---|
| `int_width` | `4` | 4 或 8（`-i4`/`-i8`） |
| `real_width` | `4` | 4 或 8（`-r8`） |
| `name_suffix` | `"_"` | COMMON 块名的尾下划线（注释云云） |
| `compiler` | `"gfortran"` | 影响 `f2c_r8` 宽度（注释云云） |
| `mixed_build` | `False` | 与原生 Fortran 共享内存时派生类型布局走编译器 ABI（`:36-40`） |

### 3.2 `_BASE_MAP` — Fortran 基类型串 → C++ 基础名（逐行，`:58-89`）

| 键 | 值 |
|---|---|
| `INTEGER` | `f2c_i{w}` |
| `INTEGER*1` / `INTEGER*2` / `INTEGER*4` / `INTEGER*8` / `INTEGER*16` | `f2c_i1` / `f2c_i2` / `f2c_i4` / `f2c_i8` / `f2c_i16` |
| `BYTE` | `f2c_i1` |
| `REAL` | `f2c_r{w}` |
| `REAL*4` / `REAL*8` / `REAL*16` | `f2c_r4` / `f2c_r8` / `f2c_r16` |
| `DOUBLE PRECISION` / `DOUBLEPRECISION` / `DOUBLE` | `f2c_r8` |
| `COMPLEX` | `f2c_c{w}`（`{w}` 是**分量**宽；`_fundamental_name` 转成总宽拼写 c8/c16） |
| `COMPLEX*8` / `COMPLEX*16` / `COMPLEX*32` | `f2c_c8` / `f2c_c16` / `f2c_c32` |
| `DOUBLE COMPLEX` | `f2c_c16` |
| `LOGICAL` | `f2c_l{w}` |
| `LOGICAL*1` / `*2` / `*4` / `*8` / `*16` | `f2c_l1` / `f2c_l2` / `f2c_l4` / `f2c_l8` / `f2c_l16` |
| `CHARACTER` | `char` |

### 3.3 `_SIZE_MAP` — Fortran 基类型串 → 字节数（逐行，`:92-119`）

| 键 | 字节 | 键 | 字节 |
|---|---|---|---|
| `INTEGER` | 4（`-i8` 时 8） | `DOUBLE PRECISION` | 8 |
| `INTEGER*1` | 1 | `DOUBLEPRECISION` | 8 |
| `INTEGER*2` | 2 | `DOUBLE` | 8 |
| `INTEGER*4` | 4 | `DOUBLE COMPLEX` | 16 |
| `INTEGER*8` | 8 | `COMPLEX` | 8（`-r8` 时 16） |
| `INTEGER*16` | 16 | `COMPLEX*8` | 8 |
| `BYTE` | 1 | `COMPLEX*16` | 16 |
| `REAL` | 4（`-r8` 时 8） | `COMPLEX*32` | 32 |
| `REAL*4` / `REAL*8` / `REAL*16` | 4 / 8 / 16 | `LOGICAL` | 4 |
| `LOGICAL*1/*2/*4/*8/*16` | 1/2/4/8/16 | `CHARACTER` | 1 |

**注意**：`_SIZE_MAP` 的 `INTEGER`=4、`REAL`=4、`COMPLEX`=8、`LOGICAL`=4 是**与 flag 无关的基线**；
真正的 flag 相关宽度由 `_resolve_width` / `_fundamental_size` 覆盖（见下）。

### 3.4 宽度解析：4-byte / 8-byte 两种模式的来源

`_resolve_width(base, flags)`（`:122-134`）：

```
base in ("INTEGER","LOGICAL")            → flags.int_width
base in ("REAL","DOUBLE PRECISION","COMPLEX") → flags.real_width
其它                                     → 4
```

即 **`-i4/-i8` 只影响 `INTEGER` 与 `LOGICAL`；`-r8` 影响 `REAL`/`DOUBLE PRECISION`/`COMPLEX`**
（`LOGICAL` 跟随 `INTEGER`，`:130-131`）。`DOUBLE PRECISION` 在任何配置下 8 字节
（`double_precision_size()` 恒返回 8，`:188-199`）。

### 3.5 名称/尺寸计算

`_fundamental_name(base, effective_width)`（`:137-164`）：
显式处理 `INTEGER`→`f2c_i{w}`、`REAL`→`f2c_r{w}`、`COMPLEX`→（分量≥8 则 `f2c_c16` 否则 `f2c_c8`）、
`DOUBLE PRECISION`→`f2c_r8`、`LOGICAL`→`f2c_l{w}`、`CHARACTER`→`char`；
其余走 `_BASE_MAP.get(base)` 并把 `{w}` 替换为 `effective_width`（`:164`）。
查不到基类型抛 `PipelineError`（`:140-143`）。

`_fundamental_size(base, effective_width, flags)`（`:167-185`）：
`INTEGER`/`REAL`/`LOGICAL` → `effective_width`；`DOUBLE PRECISION` → `double_precision_size`；
`COMPLEX` → `effective_width * 2`；其余查 `_SIZE_MAP`，查不到抛 `PipelineError`（`:182-184`）。

### 3.6 标量串的唯一权威

- `fortran_scalar_size(ftype, flags)`（`:202-260`）：
  `CHARACTER`→1；`CHARACTER*N`→N（正则 `CHARACTER\*(\d+)$`，`:236`）；
  `(INTEGER|REAL|COMPLEX|LOGICAL)*N`→**N（总字节，非分量）**（`:245-247`）；
  裸 `LOGICAL`→`flags.int_width`（`:252-253`）；其余走 `_fundamental_size`。
  无 `flags` 时用 i4/r4 默认（`:229-230`）。
- `fortran_scalar_cpp_name(ftype, flags)`（`:263-326`）：
  `CHARACTER`→`char`；`CHARACTER*N`→`fstring_type_name(N)`；带 kind 的 `*N` 查 `_BASE_MAP`；
  其余 `_fundamental_name(base, _resolve_width(...))`。

### 3.7 隐式规则值 → CppType（`fortran_rule_to_cpp_type`，`:329-410`）

输入 `rule` 可为 `(type, kind)` 元组、裸串、或 JSON 往返 `[type, kind]` 列表（`:373-376`）。
分支：

| 条件 | 结果 | 行号 |
|---|---|---|
| `base == "CHARACTER"` | `CppStringType(length=kind or 1)` | `:378-386` |
| `base in ("INTEGER","REAL")` 且 `kind==0` 或 `kind==` 默认宽 | `CppFundamentalType("f2c_i{w}"/"f2c_r{w}", w)`，`w=_resolve_width` | `:387-396` |
| 带 kind 的 `INTEGER/REAL/LOGICAL/COMPLEX/CHARACTER` | 先拼 `spelling`（COMPLEX 用 `kind*2`），再走名称/尺寸权威 | `:401-410` |
| 其余 | `CppFundamentalType(fortran_scalar_cpp_name(base), fortran_scalar_size(base))` | `:408-410` |

> **docstring 与代码矛盾**：`:351-353` 说 kind 等于默认宽时「keeps the plain
> `f2c_integer` / `f2c_real` spelling」；但代码 `:395` 返回 **显式** `f2c_i{w}` / `f2c_r{w}`。
> 且全仓库 grep `f2c_integer` 无任何出现（`src/runtime/common.h` 无此别名）。
> 同理 `fortran_scalar_cpp_name` docstring `:279-281` 称裸 `INTEGER` → `f2c_integer`，
> 代码 `:326`+`:395` 返回显式宽名。**以代码为准**。

### 3.8 反向表 `_CPP_TO_FORTRAN_BASE`（`:430-456`）

`f2c_i1/i2/i4/i8/i16 → INTEGER*1/2/4/8/16`；`f2c_r4/r8/r16 → REAL*4/8/16`；
`f2c_c8/c16/c32 → COMPLEX*8/16/32`；`f2c_l1/l2/l4/l8/l16 → LOGICAL*1/2/4/8/16`；
`char → CHARACTER`。**无裸 INTEGER/REAL 项**（生成器只发显式宽名）。
访问器 `cpp_name_to_fortran_base(cpp_name)`（`:459-468`），未知返回 `None`。

### 3.9 字面量 kind 后缀

`split_literal_kind_suffix(text)`（`:476-501`）：正则 `_(?P<suffix>\d+|[A-Za-z]\w*)$`（`:473`）。
`'1.5'→('1.5',0)`；`'1.5_8'→('1.5',8)`；`'1.5E0_8'→('1.5E0',8)`；`'1.5_r8'→('1.5',0)`（`:494`）。

### 3.10 主派发

- `fortran_to_cpp_type(ft, flags)`（`:751-764`）→ `_map_type`。
- `_map_type(ft, flags)`（`:771-809`）：
  `TYPE(name)`→`CppNamedType`（`C_PTR` 特判为 `void*`，`:786-789`）；
  `CHARACTER[...]` 非数组→`_map_character_type`；数组→`_map_array_type`；
  否则剥 `*N` 后 `_map_scalar_type`。
- `_map_character_type`（`:812-829`）：`CHARACTER*N`→`CppStringType(N)`；
  `deferred`→`CppStringType(0, deferred=True)`；`length<0`（`CHARACTER*(*)`）→`CppStringType(0)`；
  否则 `CppStringType(length or 1)`。
- `_map_scalar_type`（`:832-851`）：有 `ft.kind` 时按 `{BASE}*{kind}`（COMPLEX 用 `kind*2`）
  查表；无 kind 时用 `_resolve_width`/`_fundamental_name`/`_fundamental_size`。
- `_map_array_type`（`:854-929`）：元素类型映射后，逐维把 `dimensions` 转字符串 `extents`
  与 `lower_bounds`；`:`/`*` → extent `"0"`；显式 `[lo,hi]` → extent `(hi)-(lo)+1` 文本；
  默认下界 1。

### 3.11 数组/派生类型辅助

- `module_array_is_farrs(cpp_type)`（`:628-650`）与 `local_array_is_farrs`（`:653-683`）
  共用形状事实 `_array_shape_is_compile_time`（`:686-715`）：每个 extent 必须是**正整数**
  （`"0"` 不算，`:704`），每个 lower bound 可为负数。
- `derived_type_member_to_cpp_member(...)`（`:951-1129`）：把派生类型成员映射为
  `CppStructMember`，对 ALLOCATABLE（`:1068-1102`）、POINTER（`:1060-1066`）、
  显式形状数组（`:1105-1127`）分别处理。`mixed_build` 下 ALLOCATABLE 组件用
  `f2c::fortran_array` 描述符镜像（`:1078-1097`）。
- `_derived_member_init_to_str`（`:1132-1160`）：渲染成员初值。

### 3.12 运行时类型名帮助函数（`:504-748`）

| 函数 | 行号 | 产物 |
|---|---|---|
| `ARR_TEMPLATE` | `:512` | `"f2c::array"` |
| `fstring_type_name(n)` | `:515` | `f2c::fstring<n>` |
| `fstring_dyn_type_name()` | `:520` | `f2c::fstring_dyn` |
| `fstring_view_type_name()` | `:525` | `f2c::fstring_view` |
| `fstrs_view_type_name()` | `:530` | `f2c::fstrs_view` |
| `f2c_len_type_name()` | `:542` | `f2c_i4` |
| `int_type_name(w)` | `:547` | `f2c_i<w>` |
| `arr_type_name(elem, ndim, omit_rank)` | `:556` | `f2c::array<elem[, N]>` |
| `fortran_descriptor_type_name(elem, rank)` | `:578` | `f2c::array<elem, N, f2c::abi>` |
| `fortran_char_type_name()` | `:593` | `f2c::fortran_char` |
| `array_result_type_name` / `array_result_data_name` | `:608` / `:618` | `f2c::array_result<...>` / `f2c::result_data<...>` |
| `common_ref_type_name` | `:718` | `f2c::common_ref<T>` |
| `ptr_array_type_name` / `scalar_ptr_type_name` | `:723` / `:728` | `f2c::ptr_array<T>` / `f2c::scalar_ptr<T>` |
| `hollerith_type_name` / `hollerith_chars` | `:733` / `:738` | `f2c::hollerith<T>` / Hollerith 载荷提取 |

### 3.13 运行时别名的真实定义（`src/runtime/common.h`）

生成的 `f2c_iN` 等**不是**宏开关，而是固定别名：

实际块（`common.h:58-75`）：

| 别名 | 定义 | 行号 |
|---|---|---|
| `f2c_i1` | `int8_t` | `:58` |
| `f2c_i2` | `int16_t` | `:59` |
| `f2c_i4` | `int32_t` | `:60` |
| `f2c_i8` | `int64_t` | `:61` |
| `f2c_i16` | `__int128` | `:62` |
| `f2c_r4` | `float` | `:64` |
| `f2c_r8` | `double` | `:65` |
| `f2c_r16` | `long double` | `:73` |
| `f2c_ptr_int` | `intptr_t` | `:75` |

`f2c_l4`/`f2c_l8` 是**独立 struct**（非别名，携带逻辑语义），`struct f2c_l4` 起于
`common.h:126`（`{ int32_t val; ... }`）。

---

## 4. `src/kind_defaults.py` — 默认 kind 常量

| 常量 | 值 | 行号 |
|---|---|---|
| `KIND_CHARACTER` | `1` | `:18` |
| `KIND_DEFAULT_INT` | `4` | `:19` |
| `KIND_SINGLE_REAL` | `4` | `:20` |
| `KIND_DOUBLE` | `8` | `:21` |
| `KIND_DEFAULT` | `0` | `:34`（哨兵：「该类型的默认 kind」，把宽度决定推迟给 flag 层） |
| `INT_KIND_4_MAX_RANGE` / `INT_KIND_8_MAX_RANGE` | `9` / `18` | `:37-38` |
| `REAL_KIND_4_MAX_PREC` / `REAL_KIND_8_MAX_PREC` | `6` / `15` | `:41-42` |
| `KIND_TO_BYTE_SIZE` | `{1:1, 4:4, 4:4, 8:8}` 字典（`:45-50`，键含 `KIND_CHARACTER=1`、`KIND_DEFAULT_INT=4`、`KIND_SINGLE_REAL=4`、`KIND_DOUBLE=8`） | |

`kind_of_literal(lit_type, explicit_kind=0)`（`:53-77`）：
`DOUBLE` / `DOUBLE PRECISION`→`KIND_DOUBLE`(8)；
`REAL`/`INTEGER`/`COMPLEX`→ 有显式 kind 用显式，否则 `KIND_DEFAULT`(0)；
`CHARACTER`→`KIND_CHARACTER`(1)；其它返回 `None`。
**这是字面量自身类型给出的 kind**（`KIND(1.e0)` 等经此折叠）。

---

## 5. 隐式类型（首字母规则）— `src/hir/implicit.py`

F77 规则：首字母 `I`–`N` 默认 `INTEGER`，其余默认 `REAL`。

- `_DEFAULT_IMPLICIT`（`:40-46`）：遍历 `a`–`z`，`ijklmn` → `("INTEGER",0)`，其余 `("REAL",0)`。
- `default_implicit_rules()`（`:49-51`）：返回其副本。
- `collect_implicit_rules(hu)`（`:54-80`）：从默认表出发，应用单元内所有 `IMPLICIT`
  声明；`IMPLICIT NONE` 清空并置 `is_implicit_none=True`。返回 `(rules, is_implicit_none)`。
  **这是唯一一次遍历**（`:64-66`）。
- `default_implicit_base(name)`（`:83-92`）：返回基类型串（空名默认 `INTEGER`）。
- `default_implicit_cpp_type(name, int_width, real_width)`（`:95-117`）：
  走 `fortran_to_cpp_type(FortranType(base=base), flags)`，结果必须是 `CppFundamentalType`
  否则抛 `PipelineError`（`:113-116`）。
- `default_implicit_type_name(name)`（`:120-122`）：上者的 `.name`。

**「类型部分」即 `base`**（`INTEGER`/`REAL`）；具体宽度（4/8）由 `int_width`/`real_width`
经 `type_mapping` 决定，不在本模块内。

---

## 6. ABI 名字修饰

### 6.1 真权威：`AbiTarget`（`src/abi/target.py`）

字段（`:386-390`）：

| 字段 | 默认 | 含义 |
|---|---|---|
| `name_case` | `"lower"` | `lower` / `upper` / `preserve` |
| `name_suffix` | `"_"` | gfortran `_`；ifort/win `""` |
| `keywords` | `CXX_KEYWORDS` | C++ 保留字集合 |

方法：

| 方法 | 行号 | 规则 |
|---|---|---|
| `mangle(name)` | `:394-401` | 按 `name_case` 变大小写，再拼 `name_suffix`。`lower`→小写；`upper`→大写；其它保留 |
| `proc_symbol(name)` | `:403-413` | 返回宏调用串 `F2C_ABI_PROC(name)` |
| `module_symbol(module, name)` | `:415-422` | 返回 `F2C_ABI_MODULE(module, name)` |
| `program_entry_symbol()` | `:424-433` | 恒 `"MAIN__"` |
| `call_symbol(name, module_name)` | `:447-456` | 有模块→`module_symbol`，否则 `proc_symbol` |
| `declared_symbol(name, module_name, is_bind_c, is_program)` | `:458-472` | 优先级：`is_program`→`MAIN__`；`is_bind_c`→裸名；否则 `call_symbol` |
| `global_var_symbol(name, module_name)` | `:474-484` | 有模块→`module_symbol`；否则**裸名**（变量不做下划线修饰） |
| `char_len_module_symbol(module, name)` | `:486-495` | 返回 `F2C_ABI_CHAR_LEN_SYM(module, name)` |
| `safe_ident(name)` | `:497-506` | 若 `name in self.keywords or name in CLIB_GLOBAL_FUNCTION_NAMES` → `name + "_"`，否则原样 |

`DEFAULT_TARGET = AbiTarget()`（`:511`，gfortran on Linux）。

**下划线策略总表**：

| 符号种类 | 修饰 | 来源 |
|---|---|---|
| 非模块过程 | `name_`（宏展开） | `abi_mangle.h:19` |
| 模块过程（gfortran） | `__<mod>_MOD_<name>` | `abi_mangle.h:20` |
| 模块过程（ifort） | `<mod>_mp_<name>_` | `abi_mangle.h:28` |
| PROGRAM 入口 | `MAIN__`（无 per-compiler 修饰） | `target.py:424-433` |
| BIND(C) 过程 | 裸 C 名 | `target.py:470-471` |
| 变量 | **裸名**（不修饰） | `target.py:474-484` |
| COMMON 块名 | `name_suffix`（`_`）见 `TypeMappingFlags.name_suffix` | `type_mapping.py:36` |

> **`mangle()` 唯一调用点在** `src/cpp_ir/emitter.py:1940`（`emit_abi_func_name`）。
> 逐过程符号的实际发射走 `proc_symbol`/`module_symbol` 宏（`target.py:403`，`:415`），
> 使同一份 C++ 源码对每个目标编译器都可编译。

**宏的真实展开**（`src/runtime/abi_mangle.h`）：

| 宏 | gfortran | ifort | 行号 |
|---|---|---|---|
| `F2C_ABI_PROC(name)` | `name ## _` | `name ## _` | `:19`，`:27` |
| `F2C_ABI_MODULE(mod,name)` | `__##mod##_MOD_##name` | `mod##_mp_##name##_` | `:20`，`:28` |
| `F2C_ABI_CHAR_LEN_SYM(mod,name)` | `F2C_ABI_MODULE(mod,name) __asm__("_F." #mod "_MOD_" #name)` | `F2C_ABI_MODULE(mod,name)` | `:49-52` |
| `F2C_LOGICAL_TRUE_4/8` | `(1)` / `(1LL)` | `(-1)` / `(-1LL)` | `:78-82` |

默认（两宏都未定义）取 gfortran 分支（`:32-35`）。

### 6.2 保留字集合 `CXX_KEYWORDS`（`target.py:17-42`）

C++ 关键字全表：`alignas`…`char32_t`（`:18-32`），**外加**生成代码自身引用的全局常量
`F2C_TRUE4/F2C_TRUE8/F2C_FALSE4/F2C_FALSE8` 及其小写变体（`:40-41`）。
碰撞时加尾 `_`。

### 6.3 `CLIB_GLOBAL_FUNCTION_NAMES`（`target.py:351-374`）

C/POSIX 全局函数/typedef 名集合（`common.h` 的 include 链可见者）。由以下子集合取并（`:351-374`）：

| 子集 | 行号 | 内容 |
|---|---|---|
| `_MATH_BASE` | `:73-87` | `<math.h>` 双精度基名 |
| `_MATH_SUFFIXES` | `:90` | `("f","l","f32","f64","f32x","f64x","f128")` — 对基名派生 |
| `_MATH_EXT_BASE` | `:94-102` | glibc 扩展/C2X |
| `_NARROW_BASE` | `:106-109` | TS 18661-1 narrowing |
| `_LIBM_R_SUFFIX` | `:112-115` | `lgamma*_r` |
| `_CLIB_CTYPE`/`WCTYPE`/`WCHAR`/`STDIO`/`STDLIB`/`STRING`/`TIME`/`UNISTD`/`STAT`/`PTHREAD` | `:119-308` | 按头文件分组 |
| `_CLIB_MISC` | `:340-349` | 其余 libc/POSIX |
| `_CLIB_TYPES` | `:314-336` | typedef 名（`FILE`、`size_t`… 及 `stdin/stdout/stderr`） |

碰撞同样加尾 `_`（`:504-505`）。

### 6.4 `src/abi/mangle.py`（向后兼容薄封装）

| 符号 | 行号 | 说明 |
|---|---|---|
| `CXX_KEYWORDS` | `:15` | 从 `target` 重导出 |
| `safe_ident(name)` | `:18-25` | `@lru_cache(maxsize=65536)` 包装 `DEFAULT_TARGET.safe_ident` |
| `unique_suffix(base, used)` | `:28-41` | 不断追加 `_` 直到不在 `used`；首个候选即 `base + "_"` |
| `abi_fwd_decl_name(name, module_name, is_bind_c)` | `:45-55` | 薄别名 → `DEFAULT_TARGET.declared_symbol(...)` |
| `compiler_header_macros(compiler, int_width, real_width)` | `:58-85` | 生成 `#ifndef/#define/#endif` 守卫的编译器宏（`F2C_COMPILER_IFORT`/`F2C_ABI_*`）；`int_width`/`real_width` 被 `del`（`:70`） |

**唯一生产者/消费者**：`unique_suffix` 仅 `src/passes/lower_to_cppir.py:943` 使用
（文件作用域名去重）；`safe_ident` 被多层广泛调用（`decl_resolution.py:99` 等）。

> `AbiTarget.safe_ident` docstring（`target.py:501-503`）称「Memoized」，
> **该方法本身无缓存**；缓存只存在于 `abi/mangle.py:18` 的模块级 `safe_ident`。
> 注释云云，代码未证实（就 `target.py` 而言）。

### 6.5 `src/abi/names.py` — C++ 运行时类型名常量

常量（`:12-25`，`:154-156`）：

| 常量 | 值 | 行号 |
|---|---|---|
| `F2C_ARG_WRAPPER` | `"f2c_arg"` | `:12` |
| `F2C_INTEGER_CTOR` | `"f2c_i{w}"`（模板，仅 `CppFundamentalType` 消费） | `:18` |
| `F2C_REAL_CTOR` | `"f2c_r{w}"` | `:22` |
| `F2C_DOUBLE_CTOR` | `"f2c_r8"` | `:23` |
| `F2C_LOGICAL_CTOR` | `"f2c_l{w}"` | `:24` |
| `F2C_PTR_INT` | `"f2c_ptr_int"` | `:25` |
| `F2C_INTEGER_NAME` / `F2C_REAL_NAME` / `F2C_LOGICAL_NAME` | `"f2c_i4"` / `"f2c_r4"` / `"f2c_l4"` | `:154-156` |

帮助函数：

| 函数 | 行号 | 产物 |
|---|---|---|
| `int_cast_type_name(w)` | `:28-36` | `static_cast<f2c_i<w>>` |
| `real_cast_type_name(w)` | `:39-48` | `static_cast<f2c_r<w>>` |
| `complex_ctor_name(is_double)` | `:51-59` | `f2c_c16` / `f2c_c8` |
| `default_int_type_name(w)` | `:62-72` | `f2c_i<w>` |
| `default_real_type_name(w)` | `:75-77` | `f2c_r<w>` |
| `default_logical_type_name(w)` | `:80-82` | `f2c_l<w>` |
| `farrs_view_type_name(elem, spec)` | `:85-96` | `f2c::array<elem, rank, f2c::ext<spec>>` |
| `farrs_type_name(elem, spec)` | `:99-116` | `f2c::array<elem, rank, f2c::ext<spec>, f2c::own>` |
| `result_slot_name(elem, rank)` | `:119-129` | `f2c::result_slot<elem, rank>` |
| `logical_literal_name(w, value)` | `:132-142` | `F2C_TRUE<w>` / `F2C_FALSE<w>` |
| `range_type_name()` | `:159-172` | `f2c::range` |
| `open_section_arg(lo, hi)` | `:175-200` | `A(:)`→`f2c::sec::all`；`A(:hi)`→`f2c::sec::upto(hi)`；`A(lo:)`→`f2c::sec::from(lo)`；`A(l:h)`→`{l, h}` |
| `as_logical_fn_name()` | `:203-213` | `f2c::as_logical` |

`farrs_view_type_name`/`farrs_type_name` 内部：`rank = len(parts)//2`（`spec` 拆逗号后
一半是 extents 一半是下界，`:94-96`，`:114-116`）。

### 6.6 `src/abi/arg_classes.py` — 参数 ABI 类别词表

`ARG_ABI_CLASSES`（`:39-48`，`frozenset`，共 8 类）：

| 类 | 含义 |
|---|---|
| `array` | 整数组 / 数组元素按指针传 |
| `char_star` | CHARACTER 实参：数据指针 + 隐藏长度 |
| `char_star_null` | 非 CHARACTER 实参对 `CHARACTER*(*)` 哑元：null + 0 |
| `external_dummy` | EXTERNAL 哑元：指向调用方过程实参的指针 |
| `external_func` | 外部 FUNCTION：`reinterpret_cast<void*>(&fn)` |
| `literal` | 物化临时量（无可寻址存储） |
| `omitted` | OPTIONAL 哑元被省略：槽位里是裸 `nullptr` |
| `scalar` | 普通标量：取地址 |

`MIN_ARG_ABI_CLASSES = 8`（`:56`，下界，写死以防截断集合自证）。
`is_known_arg_abi(name)`（`:59`）；`UnknownArgAbiClass` 异常（`:64`）；
`require_arg_abi(name)`（`:74-80`，未知即抛，**不得回退默认**）。
该模块**不得 import `src.hir`**（`:29-31` × `tests/unit/test_layer_imports.py`）。

### 6.7 `src/abi/types.py`

见 §2.3。仅 `type_to_string` + `emit_type` 别名。

### 6.8 名字解析链（`cpp_name` 的生命周期）

1. `SymbolCollectorPass` 建符号：变量 `cpp_name = 小写名`（`symbol_collector.py:220` 等），
   过程 `cpp_name = emit_abi_func_name(name)`（`:198`，`:224`，`:238`，`:264`）。
2. `DeclResolutionPass._set_cpp_names`（`decl_resolution.py:89-103`）对**每个作用域**
   逐符号 `cpp_name = safe_ident(cpp_name or vname)`（`:99`），
   且若 Fortran 名撞内建（`vname.upper() in FORTRAN_INTRINSIC_TO_C or INTRINSIC_NAMES`）
   再加尾 `_`（`:100-103`）。逐作用域而非合并视图，避免被同名遮蔽者漏转义（`:92-96`）。
3. `_fix_array_extent_names`（`:105-`）把 extent 里的裸名换成 `cpp_name`。

---

## 7. `src/param_expr.py` — 编译期常量表达式求值

职责：把编译期 Fortran 常量表达式（PARAMETER 初值等）渲染为 C++ 字面量。**两条通道**：
「渲染」（返回文本）与「求值」（返回数值 `_value_of`），刻意分离（`:180-198`）。

### 7.1 数值模型表

| 名称 | 行号 | 内容 |
|---|---|---|
| `_MODEL_BY_TYPE` | `:75-80` | `f2c_r4`→`{RADIX:2,DIGITS:24,PRECISION:6,RANGE:37,MINEXPONENT:-125,MAXEXPONENT:128}`；`f2c_r8`→`{2,53,15,307,-1021,1024}` |
| `_MODEL_INQUIRIES` | `:81-82` | `{RADIX, DIGITS, PRECISION, RANGE, MINEXPONENT, MAXEXPONENT}` |
| `_VALUE_OF_FIRST_ARG` | `:93-96` | `REAL/DBLE/SNGL/FLOAT→float`；`INT→int`；`ABS→abs`；`CEILING→math.ceil`；`FLOOR→math.floor` |
| `_VALUE_OF_ALL_ARGS` | `:97` | `{MAX: max, MIN: min}` |

### 7.2 求值器

- `_numeral_value(text)`（`:100-118`）：把已渲染文本解析成 `int`/`float`，否则 `None`。
- `_literal_value(expr)`（`:122-139`）：`INTEGER` 剥 kind 后缀后取数值；`REAL`/`DOUBLE`
  同理；其它（CHARACTER/COMPLEX）返回 `None`。
- `_model_inquiry_value(name, expr, target_cpp_type)`（`:142-177`）：取第一个参数的
  `cpp_type.name`（无类型时若参数是字面量则用声明类型），查 `_MODEL_BY_TYPE`；
  未知模型返回 `None`（`:174-177`）。
- `_value_of(expr, param_values, target_cpp_type)`（`:180-217`）：
  分派 `HirLiteral`/`HirVariable`/`HirUnaryOp`/`HirBinaryOp`/`HirFunctionCall`。
- `_binary_value`（`:220-256`）：支持的运算符 `+`、`-`、`*`、`/`、`**`（`:239-256`）。
  `/` 整数相除用 `//`（地板除），除零返回 `None`（`:245-248`）；
  `**` 整数底负整数指数返回 `None`（`:249-251`）。
- `_call_value`（`:259-296`）：`MODEL` 查询→`_model_inquiry_value`；
  其余只在 `_VALUE_OF_FIRST_ARG`/`_VALUE_OF_ALL_ARGS` 表中折叠；异常
  （`OverflowError/ValueError/TypeError`）返回 `None`（`:293-296`）。

### 7.3 渲染器

- `resolve_hir_param_expr(expr, param_values, target_cpp_type)`（`:299-328`）顶层分派。
- `seed_param_values_from_imports(...)`（`:331-368`）：把 USE 导入的模块 PARAMETER
  折叠进 `param_values`（同时登记本地名与原名的渲染字面量，`:366-368`）；
  PARAMETER 数组被跳过（`:358-359`）。
- `_resolve_array_constructor`（`:371-389`）：`{e1, e2, ...}`，任一元素非常量则 `None`。
- `literal_to_cpp(lit_type, value)`（`:392-423`）：`INTEGER`→`str(value)`；
  `REAL`/`DOUBLE`→剥后缀、无小数点/指数则补 `.0`；`LOGICAL`→`true`/`false`；
  `CHARACTER`→带转义的 `"..."`。
- `_complex_type_name`（`:426-437`）/`_as_complex`（`:440-462`）：把 REAL 值按声明
  的 `f2c_c8`/`f2c_c16` 包成 `{text, 0.0}`。
- `_resolve_literal`（`:465-484`）/`_resolve_hollerith`（`:487-507`）/
  `_resolve_binary`（`:525-531`）/`_resolve_unary`（`:534-547`）/`_resolve_call`（`:562-622`）。
  `_resolve_unary` 只折叠 `+`/`-`，`.NOT.` 返回 `None`（`:539-543`）。
- `_BITOP_TEMPLATED`（`:556-559`）：位运算内建 → 运行时模板 helper，渲染时把声明类型
  作为显式模板参数。
- `_resolve_call` 特判：`SELECTED_REAL_KIND`→`8`（P>6）否则 `4`（`:571-575`）；
  `SELECTED_INT_KIND`→`8`（P>9）否则 `4`（`:576-580`）；`MODEL` 查询（`:587-590`）；
  表项含 `{w}` 时从 `target_cpp_type.name` 的**尾部数字**替换（`:601-608`），
  仍未解析则返回 `None`（`:609-610`）。

---

## 8. `src/intrinsics.py` — 内建映射表

### 8.1 `FORTRAN_INTRINSIC_TO_C`（`:92-340`）

**结构**：`Dict[str, str]`。**键 = UPPER CASE 的 Fortran 内建名**（`:89`）；
**值 = C++ 运行时函数名或表达式串**，可含 `{w}` 占位符（由消费者按文件宽替换）。
全表仅此一处定义（grep `FORTRAN_INTRINSIC_TO_C =` 唯一命中 `:92`）。

主要条目（分组，逐条 `intrinsics.py:行号`）：

| Fortran 名 | C++ 值 | 行号 |
|---|---|---|
| `ARITH_IF_NEG` / `ARITH_IF_ZERO` | `f2c::arith_if_neg` / `f2c::arith_if_zero` | `:97-98` |
| `ABS` / `IABS` / `CABS` / `CDABS` | `f2c::abs` | `:99-100`,`:109-110` |
| `DABS` | `std::fabs` | `:101` |
| `SQRT` / `DSQRT` | `std::sqrt` | `:102-103` |
| 复数初等 `CSQRT/CEXP/CCOS/CLOG/CSIN` | `f2c::csqrt/cexp/ccos/clog/csin` | `:104-108` |
| 三角/指对 `SIN/DSIN/COS/…/LOG10/ALOG10/DLOG10` | `std::sin/cos/tan/acos/asin/exp/log/log10` | `:111-126` |
| `SIGN/DSIGN/ISIGN` | `f2c::sign` / `f2c::sign_double` / `f2c::sign_int` | `:127-129` |
| `DIM/IDIM/DDIM` | `f2c::dim_real/dim_int/dim_double` | `:130-132` |
| `MAX/MAX0/MAX1/AMAX0/AMAX1/DMAX1` | `f2c::max_double/max0/max1/amax0/amax1/dmax1` | `:133-138` |
| `MIN/MIN0/MIN1/AMIN0/AMIN1/DMIN1` | `f2c::min_double/min0/min1/amin0/amin1/dmin1` | `:139-144` |
| `MOD` / `MODULO` | `f2c::mod_int` / `f2c::modulo_int` | `:145-146` |
| `AMOD` / `DMOD` | `std::fmod` | `:147-148` |
| `INT/IFIX/IDINT` | `static_cast<f2c_i{w}>` | `:150-152` |
| `REAL` | `f2c::real` | `:153` |
| `FLOAT` | `static_cast<f2c_r{w}>` | `:154` |
| `DBLE/DREAL/DFLOAT` | `f2c::dble/dreal/static_cast<double>` | `:155-157` |
| `CMPLX/DCMPLX` | `f2c::cmplx_float/cmplx_double` | `:158-159` |
| `CONJG/DCONJG/AIMAG/IMAG/DIMAG` | `f2c::conjg/dconjg/aimag/aimag/dimag` | `:160-164` |
| `AINT/DINT` | `std::trunc` | `:165-166` |
| `ANINT/DNINT` | `f2c::anint` | `:167-168` |
| `NINT/IDNINT` | `f2c::nint<f2c_i{w}>` | `:171-172` |
| `EXPONENT` | `f2c::exponent<f2c_i{w}>` | `:177` |
| `LEN/LEN_TRIM` | `f2c::len<f2c_i{w}>` / `f2c::len_trim<f2c_i{w}>` | `:182-183` |
| `TRIM` | `f2c::trim` | `:184` |
| `INDEX/ICHAR/IACHAR/LNBLNK` | `f2c::index<f2c_i{w}>` / `f2c::ichar<...>` / `f2c::lnblnk<...>` | `:185-190` |
| `CHAR/ACHAR` | `static_cast<char>` | `:188-189` |
| `DATAN2` | `f2c::atan2_double` | `:194` |
| `FLOOR/CEILING` | `f2c::floor<f2c_i{w}>` / `f2c::ceiling<f2c_i{w}>` | `:199-200` |
| 位运算 `AND/OR/XOR/NOT/IAND/IOR/IEOR` | `f2c::bit_and/or/xor/not/iand/ior/ieor<f2c_i{w}>` | `:201-207` |
| `TRANSFER` | `f2c::transfer` | `:208` |
| `BTEST/IBCLR/IBSET/ISHFT` | `f2c::btest/ibclr/ibset/ishft<f2c_i{w}>` | `:209-216` |
| 数组归约 `SUM/PRODUCT/MAXVAL/MINVAL` | `f2c::sum/product/maxval/minval` | `:217-220` |
| `MAXLOC/MINLOC` | `f2c::maxloc<f2c_i{w}>` / `minloc<...>` | `:221-222` |
| `EXIT` | `std::exit` | `:223` |
| `SIZE` | `f2c::size<f2c_i{w}>` | `:224` |
| `DOT_PRODUCT/MATMUL/TRANSPOSE` | `f2c::dot_product/matmul/transpose` | `:225-227` |
| `ANY/ALL/COUNT` | `f2c::any/all/count<f2c_i{w}>` | `:228-230` |
| `CSHIFT/EOSHIFT/PACK/UNPACK/RESHAPE` | `f2c::…` | `:231-235` |
| `ADJUSTL/ADJUSTR` | `f2c::adjustl/adjstr` | `:236-237` |
| `ATAN/ATAN2/ATAND/COSD/SIND/TAND` | `std::atan` / `f2c::atan2/atand/cosd/sind/tand` | `:238-243` |
| `ASSOCIATED/ALLOCATED/LOC/MALLOC/FREE` | `f2c::associated/allocated/loc/malloc/free` | `:244-248` |
| 双曲 `TANH/DTANH/SINH/COSH` | `f2c::tanh/sinh/cosh` | `:249-252` |
| `ERF/ERFC/GAMMA/LGAMMA` | `std::erf/erfc/tgamma/lgamma` | `:253-256` |
| 字符串比较 `LGE/LGT/LLE/LLT` | `f2c::lge/lgt/lle/llt` | `:257-260` |
| `SNGL/SIZEOF` | `f2c::sngl/size_of` | `:261-262` |
| `HUGE/TINY/EPSILON` | `f2c::huge/tiny/epsilon` | `:263-265` |
| MODEL 查询 `RADIX/DIGITS/PRECISION/RANGE/MINEXPONENT/MAXEXPONENT` | `f2c::model_*` | `:269-274` |
| `SHAPE` / `PRESENT` | `f2c::shape` / `present_` | `:275-276` |
| IEEE `IEEE_VALUE/IEEE_IS_NAN/IEEE_SUPPORT_INF/IEEE_SUPPORT_NAN` | `f2c::ieee_*` | `:278-289` |
| `SYSTEM/IARGC/RAND/RAN/KIND/SELECTED_INT_KIND` | `f2c::system/iargc<f2c_i{w}>/rand/rand/kind/selected_int_kind` | `:290-295` |
| I/O `OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE/WRITE/READ` | `f2c::open/close/rewind/backspace/endfile/write/read` | `:297-303` |
| `ETIME/DATE/TIME/CPU_TIME/GETENV/…/GETARG/POW/STOP/FLUSH` | `f2c::…` | `:306-321` |
| `SCAN/VERIFY/IDO/IDO_REF/VECTOR_SUBSCRIPT/RAW_ARRAY_SLICE[_WRITE]` | `f2c::…` | `:322-328` |
| `_WRITE_NAMELIST/_READ_NAMELIST/_SPRINTF/_SSCANF/_INQUIRE_FILE/_INQUIRE` | `f2c::…` | `:330-335` |
| `_INIT_COMMAND_ARGS` | `f2c::init_command_args` | `:339` |

### 8.2 其它表

| 表 | 行号 | 内容 |
|---|---|---|
| `ARRAY_VALUED_INTRINSICS` | `:20-29` | 结果为**数组**的内建：`MATMUL/TRANSPOSE/RESHAPE/CSHIFT/EOSHIFT/PACK/UNPACK/SHAPE` |
| `ELEMENTAL_ARRAY_DIRECT` | `:44-49` | 有直接数组重载：`ABS/IABS/CABS/CDABS` |
| `ELEMENTAL_ARRAY_IMPLIED_DO` | `:66-80` | 仅标量重载、需按元素展开：`DABS/SQRT/DSQRT/SIN/…/REAL/DBLE/SNGL` |
| `ELEMENTAL_INTRINSICS` | `:85` | 上两者之并 |
| `INTEGER_RETURNING_INTRINSICS` | `:57-64` | 返回默认 INTEGER 的内建集合 |
| `TYPE_DIRECTED_INTRINSICS` | `:358-379` | 泛型内建按操作数类型类选 helper：`MAX`/`MIN`（键 `int`/`f2c_r4`/`f2c_r8`/`f2c_r16`），`SQRT`（real→`std::sqrt`，complex→`f2c::csqrt`） |
| `REDUCTION_TYPE_INTRINSICS` | `:397` | `{MAX, MIN}`（结果的 type/kind 是参数提升） |
| `_COMPLEX_COMPONENT_WIDTH` | `:403` | `{f2c_c8:4, f2c_c16:8, f2c_c32:16}` |
| `INTRINSIC_NAMES` | `:572-578` | `FORTRAN_INTRINSIC_TO_C.keys()` ∪ 额外名集合（`TRIM/LEN_TRIM/SCAN/VERIFY/REPEAT/…`） |
| `BUILTIN_ARG_STRATEGY` | `:586-604` | 内置运行时**子程序**的实参包装策略（`passthrough`/`flush_special`/`addr_for_scalar`/`deref_string`/`deref_array`/`passthrough_zero`） |
| `BUILTIN_RUNTIME_NAME` | `:617-619` | `{"second": "f2c::second"}` |
| `INTRINSIC_MODULE_CONSTANTS` | `:633-654` | `IEEE_ARITHMETIC`/`ISO_FORTRAN_ENV`/`ISO_C_BINDING` 的命名常量 → C++ 引用 |
| `INTRINSIC_MODULE_KINDS` | `:656-674` | `ISO_FORTRAN_ENV` / `ISO_C_BINDING` 的 kind 选择符 → 字节数 |
| `INTRINSIC_MODULE_NAMES` | `:676-679` | 上两者模块名之并 |

### 8.3 函数

| 函数 | 行号 | 说明 |
|---|---|---|
| `complex_type_name(component_width)` | `:406-424` | 分量宽 → `f2c_c8/c16/c32`；未知回退 `f2c_c8` |
| `conversion_cast_width(name, operand_cpp_name, real_width)` | `:427-455` | 无 kind 的 `REAL/FLOAT` 目标宽；返回 `None` 表示运行时重载已正确 |
| `type_directed_runtime_name(name, type_key)` | `:458-478` | 查 `TYPE_DIRECTED_INTRINSICS`，无则 `None` |
| `type_key_of_cpp_type(cpp_type)` | `:481-513` | 单个 C++ 类型 → 表键（整数共享 `"int"`；实数/复数用自身名） |
| `dominant_type_key(cpp_types)` | `:532-564` | 多操作数的支配键（`_NUMERIC_CLASS_RANK = {int:1, real:2, complex:3}`，`:529`；同类取更宽） |
| `intrinsic_module_constant_ref(name)` | `:682-692` | → C++ 引用 或 `None` |
| `intrinsic_module_kind(name)` | `:695-706` | → kind 数值 或 `None` |
| `intrinsic_module_entity(name)` | `:709-720` | 是否为固有模块实体 |
| `complex_ctor_for_kind(width)` | `:723-730` | `f2c::cmplx_double`（≥8）否则 `f2c::cmplx_float` |
| `runtime_name(name, int_width, real_width)` | `:733-755` | 表查得值；若含 `{w}`，含 `f2c_i` 用 `int_width` 否则 `real_width`；查不到返回原名 |

**键大小写约定**：全部表键为 **UPPER CASE**（`:89`，`:566-571`）。`runtime_name`
内部 `fortran_name.upper()`（`:748`），`type_directed_runtime_name` 同样 `.upper()`
（`:478`）；`intrinsic_module_*` 亦 `.upper()`（`:689`，`:704`）。

---

## 9. `src/io_specifiers.py` 与 `src/output_layout.py`

### 9.1 `io_specifiers.py` — I/O 说明符词表

| 项 | 行号 | 内容 |
|---|---|---|
| `_io_statement_fields()` | `:36-38` | `IoStatement` 的**全部 dataclass 字段名**（派生，非手写） |
| `INQUIRE_RESULT_VARS` | `:56-58` | 派生自 `_io_statement_fields()` 中 `endswith("_var")` 的字段，∪ `{"iolength_expr"}` |
| `MIN_INQUIRE_RESULT_VARS` | `:66` | `15`（下界，防派生集近乎为空） |
| `CHAR_EXPR_IO_SPECS` | `:81-83` | 声明式：`{status, access, form, blank, position, action, delim, pad}` |
| `MIN_CHAR_EXPR_IO_SPECS` | `:85` | `8` |

权威策略：INQUIRE 结果说明符**从 AST 派生**（`:21-25`）；CHAR-expr 说明符是 AST
不携带的语义分类，故**显式声明**并由守卫双向核对（`:76-80`）。

### 9.2 `output_layout.py` — 注意：与类型/格式**无关**

该模块是**输出目录布局**权威，不是 I/O 格式权威。规则：源相对其所在树根
的路径（`:1-40`）。函数：`assign_dirs`（`:52-82`）、`final_dirs`（`:85-102`）、
`_owning_root`（`:105-112`）、`roots_from_compile_commands`（`:115-148`）、
`find_repo_root`（`:151-165`）、`stem_key`（`:168-180`）。
在本文范围外，仅记录以免误认。

---

## 10. 不一致点 / 待确认

| 项 | 位置 | 说明 |
|---|---|---|
| `get()` docstring 与实现不符 | `symbol_table.py:10-14`，`:26-33` vs `:383-396` | docstring 称有「merged (flat) view」回退；代码无回退。以代码为准 |
| `fortran_rule_to_cpp_type` docstring 与实现不符 | `type_mapping.py:351-353` vs `:395` | docstring 称默认宽保留 `f2c_integer`/`f2c_real`；代码返回显式 `f2c_i{w}`/`f2c_r{w}` |
| `fortran_scalar_cpp_name` docstring 与实现不符 | `type_mapping.py:279-281` vs `:326`/`:395` | 同上 |
| `f2c_integer` / `f2c_real` 别名 | 全仓库 | grep 无任何出现（含 `src/runtime/common.h`）；是历史名，docstring 残留 |
| `AbiTarget.safe_ident`「Memoized」 | `target.py:501-503` | 该方法无缓存；缓存只在 `abi/mangle.py:18` 的包装上 |
| `HirSymbol.storage_class` 取值 | `hir/nodes.py:88` | 注释列了 4 个取值；本文未证实全部生产点，标 `待确认` |
| `TypeMappingFlags.name_suffix` / `compiler` | `type_mapping.py:36-37` | 注释称影响 COMMON 名/`f2c_r8` 宽度；本文未定位消费点，标 `待确认` |
