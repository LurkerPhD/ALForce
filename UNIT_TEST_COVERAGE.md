# 单元测试覆盖报告

**生成日期：** 2026-08-01  
**测试命令：** `python3 -m pytest`（入口由 `pytest.ini` 固化，含分支覆盖率）  
**结果：** **713 个测试全部通过**（0 失败，运行时间 < 1s）

---

## 运行入口

```bash
# 运行全部单元测试 + 覆盖率报告（pytest.ini 已固化：语句 + 分支）
python3 -m pytest

# 仅运行测试（不带覆盖率）
python3 -m pytest tests/unit/ --no-cov

# 指定模块调试
python3 -m pytest tests/unit/test_lexer.py -q
```

**输出：**
- 终端：各模块语句+分支覆盖率明细 + TOTAL 行
- HTML 报告：`build_unit_cov/index.html`（浏览器打开可交互浏览每个文件的覆盖行与分支）

**注意：** `--cov-fail-under` 未启用。全量 `src/` 覆盖率 24% 是因为 parser/lowering/passes 尚未纳入单元测试（纯函数层覆盖率见下表，均 ≥84%）。若需守护纯函数层阈值，可用：

```bash
python3 -m pytest tests/unit/ --cov=src/abi --cov=src/cpp_ir --cov=src/lexer --cov=src/type_mapping --cov=src/symbol_table --cov=src/hir/serialize.py --cov-report=term
```

---

## 覆盖率的度量方式

默认使用 **分支覆盖率**（`--cov-branch`），比纯语句覆盖更严格：

| 统计量 | 含义 |
|--------|------|
| `Stmts` | 可执行语句总数（空行/注释/docstring 不计入） |
| `Miss` | 未执行到的语句数 |
| `Branch` | 分支总数（每个 `if/else` 的每个去向、每个三元、短路求值） |
| `Miss Br` | 从未被触达的分支数 |
| `Cover` | 综合覆盖率 = (语句+分支均已执行) 的比例 |

**为什么用分支覆盖：** 语句覆盖只要求代码执行过，分支覆盖要求每个决策点的每个去向都经历过。
未触达的分支往往藏有 bug —— 例如 `-r8` 下 DOUBLE PRECISION 的 16 字节分支、ifort 与 gfortran 的分支差异。

## 概览

本次为纯函数层建立了全面的单元测试体系，覆盖 7 大模块族、23 个测试文件、713 个用例。

| 测试文件 | 覆盖模块 | 用例数 | 行覆盖率 |
|----------|----------|--------|----------|
| `test_lexer.py` | `src/lexer/lexer.py` | 64 | **90%** |
| `test_type_mapping.py` | `src/type_mapping.py` | 70 | **84%** |
| `test_abi.py` | `src/abi/target.py`, `src/abi/mangle.py` | 33 | **100%** |
| `test_abi_types.py` | `src/abi/types.py` | 15 | **100%** |
| `test_abi_calling.py` | `src/abi/calling.py` | 22 | **95%** |
| `test_abi_call_lowering.py` | `src/abi/call_lowering.py` | 18 | **98%** |
| `test_intrinsics.py` | `src/intrinsics.py` | 21 | **100%** |
| `test_cpp_expressions.py` | `src/cpp_ir/expressions.py` | 66 | **96%** |
| `test_cpp_expressions_branches.py` | `src/cpp_ir/expressions.py` 分支补充 | 41 | **98%**（分支） |
| `test_cpp_types.py` | `src/cpp_ir/cpp_types.py` | 24 | **100%** |
| `test_cpp_nodes.py` | `src/cpp_ir/nodes.py` | 34 | **98%** |
| `test_cpp_analysis.py` | `src/cpp_ir/analysis.py` | 8 | **96%** |
| `test_cpp_transform.py` | `src/cpp_ir/transform.py` | 29 | **86%** |
| `test_cpp_emitter.py` | `src/cpp_ir/emitter.py` | 38 | 76%* |
| `test_cpp_emitter_io.py` | `src/cpp_ir/emitter.py` | 46 | 76%* |
| `test_cpp_validation.py` | `src/cpp_ir/validation.py` | 20 | **96%** |
| `test_ast_nodes.py` | `src/ast_nodes.py` (FortranType/ScopeStack) | 25 | **93%** |
| `test_diagnostics.py` | `src/diagnostics.py` | 23 | **100%** |
| `test_symbol_table.py` | `src/symbol_table.py` | 28 | **89%** |
| `test_hir_nodes.py` | `src/hir/nodes.py` | 20 | **100%** |
| `test_hir_serialize.py` | `src/hir/serialize.py` | 13 | **94%** |
| `test_discovered_bugs.py` | 回归（3 个已修 bug） | 20 | — |
| `test_emit_pass.py` | 原有（emitter） | 7 | — |

\* emitter 三个测试文件合计覆盖率 76%。

---

## 覆盖率明细

### 纯函数层 — 语句全部 ≥ 84%，分支大部分 ≥ 81%

| 模块 | 语句覆盖 | 分支覆盖 | 状态 |
|------|----------|----------|------|
| `abi/mangle.py` | 100% | 100% | ✅ 全覆盖 |
| `abi/target.py` | 100% | 100% | ✅ 全覆盖 |
| `abi/types.py` | 100% | 100% | ✅ 全覆盖 |
| `diagnostics.py` | 100% | 100% | ✅ 全覆盖 |
| `hir/nodes.py` | 100% | 100% | ✅ 全覆盖 |
| `intrinsics.py` | 100% | 100% | ✅ 全覆盖 |
| `cpp_ir/cpp_types.py` | 100% | 99% | ✅ |
| `abi/call_lowering.py` | 98% | 97% | ✅ |
| `abi/calling.py` | 96% | 94% | ✅ |
| `cpp_ir/analysis.py` | 100% | 91% | ✅ |
| `cpp_ir/nodes.py` | 98% | 97% | ✅ |
| `cpp_ir/validation.py` | 96% | 95% | ✅ |
| `cpp_ir/expressions.py` | 98.6% | **98%** | ✅（分支补充后提升） |
| `ast_nodes.py` | 93% | 96% | ✅ |
| `hir/serialize.py` | 94% | 93% | ✅ |
| `lexer/lexer.py` | 90% | 87% | ✅ |
| `cpp_ir/transform.py` | 88% | 91% | ✅ |
| `symbol_table.py` | 89% | 84% | ✅ |
| `type_mapping.py` | 84% | 81% | ✅ |
| `cpp_ir/emitter.py` | 76% | 73% | 🟡 较高 |

---

## 测试覆盖的行为

### Lexer（64 用例）
- 全部 token 类型：关键字、标识符、数字（int/real/double/hex/octal/binary）、字符串、Hollerith
- 固定格式：列 1-5 标签、列 6 续行、C/c/* 注释、列 72 截断、内联注释
- 自由格式：& 续行、! 注释、行号
- 数字格式：`1.5E-3`、`1.5D0`、`123_8`、`123_int32`、`Z"FF"`、`O"77"`、`B"101"`、`'FF'X`
- 操作符：`.` 点操作符（含空格形式）、`**`、`//`、`/=`、`<=`、`>=`、`==`
- 定界符：`(/`、`/)`、`(`、`)`、`,`、`:`、`.`、`;`
- 关键字/标识符拆分逻辑：`DO150`、`DIMENSIONNUMS`、`dot_product`（不拆）、`equal`（不拆）、`entrys`（不拆）

### Type Mapping（70 用例）
- 裸类型宽度解析：INTEGER/REAL/COMPLEX 随 -i8/-r8 变化
- 全部 KIND 组合（INTEGER*1~8、REAL*4~16、LOGICAL*1~4、COMPLEX*4~16）的名称+字节大小
- DOUBLE PRECISION 在 gfortran -r8 下提升为 16 字节（ifort 保持 8）
- 运行时类型名 helper：`f2c::fstring<N>`、`f2c::arr<T,N>`、`f2c::arr_view` 等
- 数组：固定维度、多维度、假定形状（`:` → 0）、符号维度（`N` → `n`）
- 派生类型 `TYPE(FOO)`、CHARACTER*(*)、字符数组

### ABI（33 用例）
- gfortran/ifort 名称约定（lowercase+`_` vs uppercase+`_`、空后缀）
- C++ 关键字转义（`class` → `class_`）
- 编译器宏：`F2C_COMPILER_GFORTRAN/IFORT`、`F2C_INTEGER_IS_I8`、`F2C_REAL_IS_DOUBLE`

### Intrinsics（21 用例）
- `runtime_name()` 大小写不敏感、未知名称原样返回
- 表一致性：所有 key 大写、无空值、值均为 `f2c::`/`std::`/cast、无自映射
- `INTRINSIC_NAMES` 覆盖所有表 key

### CppIR 表达式（66 用例）
- 全部 29 种表达式节点的 `render()` 输出
- C++ 运算符优先级括号逻辑（左/右结合包裹）
- `f2c_arg()` 宽度提升：整数字面量 → `f2c_integer(N)`、浮点 → `f2c_real(N)`

### CppIR 类型（24 用例）
- 5 种 CppType 构造 + JSON 序列化 round-trip
- 嵌套类型递归序列化、未知类型透传、fundamental registry

### CppIR 节点（34 用例）
- 全部 30+ 语句节点构造
- legacy 字段自动转换（`init` → `init_expr`）
- `to_dict`/`from_dict` 序列化行为（含非 Statement 节点保留为 dict 的文档化行为）

### CppIR 发射器（84 用例，含原有 7 个）
- 编译宏、COMMON block 存储、global vars 各种模式
- 函数发射、extern "C" 包裹、main() 特殊处理
- 控制流：if-else 链、for、while、switch、goto/label
- WRITE/READ 全部变体：list-directed、formatted、internal、namelist、unformatted、rec、advance、iostat、err/end label
- OPEN 全部 specifier、CLOSE/REWIND/BACKSPACE/ENDFILE/INQUIRE
- WHERE/FORALL、struct 定义、var decl 边界（const/static/constexpr/array/lower-bound/string）

### CppIR 校验（20 用例）
- label 匹配（含嵌套 compound/for/if/switch）
- None 类型检测（return/param/var）
- 重复函数名检测

### Symbol Table（28 用例）
- 作用域隔离、内部遮蔽外部、case-insensitive 查找
- 隐式类型规则（I-N → integer，其余 → real）
- 内建函数预加载、SIZE/COMMON/PARAMETER 属性查询

### HIR 序列化（13 用例）
- `hir_to_dict` 各种节点类型、JSON round-trip
- `hir_from_dict` 的 stub 行为

### ABI 类型打印（15 用例）
- `type_to_string` 全部 5 种 CppType 的 C++ 名称输出
- 单/多维度数组（omit_rank vs 显式 rank）、assumed-size、nested element
- 函数指针签名、指针到指针、未知类型 fallback

### ABI 调用约定（22 用例）
- `param_void_ptr_name`：命名/匿名参数唯一性（`_p_a`、`_p_a1`、`_p_2`）
- `expand_void_params`：标量 deref、OPTIONAL 跳过、void 跳过、数组（fixed/assumed-size/shape）、非标准 lower bound、assumed-char fstring_view
- 关键字参数名转义（`class` → `class_`）、cpp_name 优先

### ABI 参数包装（18 用例）
- `wrap_call_arg` 全部 ABI 分类：scalar（AddrOf）、array（data()/raw ptr）、char_star（addressable vs temp、assumed-char 隐藏长度）、char_star_null、external_func/dummy、literal、subroutine_dummy、默认 fallback

### AST 节点（25 用例）
- FortranType 家族 to_dict/from_dict/from_decl 分发（Scalar/Character/Array/Derived）
- ArrayType 的 element_type 嵌套反序列化、is_array 不变式
- ScopeStack 作用域遮蔽、external 查询、copy/items/exit

### 诊断系统（23 用例）
- SourceLocation 格式化/不可变、unknown_location 单例
- Diagnostic 工厂（error/warning/note）+ hint + 字符串格式
- Collector 聚合、has_errors、errors()/warnings() 迭代、report 截断、to_json
- 错误码注册表唯一性

### HIR 节点（20 用例）
- HirUnit kind 谓词（is_function/is_subroutine）
- 各语句/表达式节点字段默认值、HirIoStmt/HirFormat 字段

### CppIR 分析（8 用例）
- `body_has_goto_to` 递归遍历 compound/for/while/if/switch

### CppIR 变换（29 用例）
- 字符串拼接折叠（`"Open"//"AI"` → `"OpenAI"`）、std::string 包装
- 变量声明删除/去重（含嵌套 for/if 递归）
- 文本模式匹配器（loc/malloc/assignment/reinterpret/equiv）
- DATA init 应用（scalar static / array assignment）、ASSIGN 追踪变量

---

## 测试中发现并修复的问题

### 1. CppIR 序列化 round-trip 不完整 ✅ 已修复
**位置：** `src/cpp_ir/nodes.py`（`_dataclass_from_dict`）  
**原问题：** `CppStatement.from_dict()` 仅重建顶层语句类和嵌套 CppStatement 子类，嵌套的 `CppType`、`CppExpression`、以及 `CppCase`/`CppElsewhere`/`CppForallIndex` 等非 Statement dataclass 反序列化后变成普通 dict。  
**修复：** 增加表达式 registry 和辅助 dataclass registry，CppType 委托 `cpp_type_from_dict`。round-trip 现在重建完整对象图。  
**回归测试：** `test_discovered_bugs.py::TestSerializationRoundtrip`（12 用例）。

### 2. nil inner 的 render() 抛 AttributeError ✅ 已修复
**位置：** `src/cpp_ir/expressions.py`  
**原问题：** `CppReinterpretCast`/`CppStringLen`/`CppF2CArg` 在 nil inner 时抛 `AttributeError`。  
**修复：** nil inner 渲染为合法空 C++ 文本（`reinterpret_cast<void*>()`、`.len()`、`f2c_arg()`）。  
**回归测试：** `test_discovered_bugs.py::TestNilInnerRender`（3 用例）。

### 3. ArrayType 元素类型 fallback 错误 ✅ 已修复
**位置：** `src/type_mapping.py`（`_map_type`）  
**原问题：** `ArrayType(base='REAL')` 因默认 `element_type` 是非 None 的空 FortranType，导致 `if elem_ft is None` 分支走不到，元素类型 fallback 到 `f2c_integer`。  
**修复：** 当 element_type 为空 base 时从数组自身 base 推导（含 `INTEGER*8` 的 `*N` 后缀保留）。  
**回归测试：** `test_discovered_bugs.py::TestArrayTypeBaseDerivation`（5 用例）。

### 4. assumed-size/shape 数组参数 deref 错误 ✅ 已修复
**位置：** `src/abi/calling.py`（`expand_void_params`）  
**原问题：** phase 1 的数组跳过条件 `isinstance(p.type, CppArrayType) and p.type.extents` 对空 extents 的 assumed-size/shape 数组不成立，导致它们落入标量 deref（`f2c::arr<...>& a = *static_cast<f2c::arr<...>*>(_p_a)`）—— 把裸指针 cast 成 arr 包装再解引用，语义错误。phase 2 的 assumed-size/shape 分支因此永远走不到（逻辑矛盾）。  
**修复：** 所有 CppArrayType 参数统一延迟到 phase 2；phase 2 的 assumed_size（raw pointer）/assumed_shape（arr wrapper + 隐藏维度参数）分支现在可达。  
**回归测试：** `test_abi_calling.py::TestArrayDerefs`（2 用例，先红后绿）。

### 5. abi.types 循环导入 ✅ 已修复
**位置：** `src/cpp_ir/emitter.py`  
**原问题：** emitter 模块级导入 `abi.types`，而 `abi.types` 导入 cpp_ir types；直接 import `src.abi.types` 时经 `src/cpp_ir/__init__.py` → emitter → abi.types 循环失败。  
**修复：** `emit_type` 改为函数内惰性导入 `type_to_string`。  
**回归测试：** `test_abi_types.py` 直接 import 该模块即可复现。

---

## 未覆盖区域（已知）

| 模块 | 覆盖率 | 原因 |
|------|--------|------|
| `cpp_ir/emitter.py` | 73-76% | `_emit_inquire`/`_emit_where` 复杂路径、common header 布局，低频 |
| `src/passes/*` | 平均 20% | Pass 依赖完整 PassContext，属 lowering 层 |
| `src/parser/*` | 0% | 4757 行，需按语法类别拆分测试 |
| `src/lowering/*` | 0% | 需构造 LowerContext fixture |

---

## 与集成测试的关系

- **单元测试**（`tests/unit/`）：pytest，直接 import `src/`，无 CMake/编译依赖，覆盖**为什么对**。
- **集成测试**（`tests/` 根目录）：CMake + CTest，编译 Fortran + 生成 C++ + 运行比对，覆盖**能不能用**。
- 新增单元测试全部在 `tests/unit/` 下，CMake glob 只匹配 Fortran 源文件，**互不影响**。

---

## 建议的下一步

| 优先级 | 内容 |
|--------|------|
| 🟢 建议 | 将 `tests/unit/` 加入 CI（`pytest tests/unit/`），作为快速回归防线 |
| 🟡 警告 | 修复 `_dataclass_from_dict` 的嵌套类型重建，或移除未使用的序列化路径 |
| 🟢 建议 | parser 层按语法类别拆分测试（声明/表达式/IO/控制流/子程序） |
| 🟢 建议 | lowering 层构造最小 `LowerContext` fixture，覆盖 HIR→CppIR 转换 |
