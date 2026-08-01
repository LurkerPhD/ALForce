# 单元测试覆盖报告

**生成日期：** 2026-08-01  
**测试命令：** `python3 -m pytest`（入口由 `pytest.ini` 固化，含分支覆盖率）  
**结果：** **532 个测试全部通过**（0 失败，运行时间 < 1s）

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

本次为纯函数层建立了全面的单元测试体系，覆盖 6 大模块族、15 个测试文件、532 个用例。

| 测试文件 | 覆盖模块 | 用例数 | 行覆盖率 |
|----------|----------|--------|----------|
| `test_lexer.py` | `src/lexer/lexer.py` | 64 | **90%** |
| `test_type_mapping.py` | `src/type_mapping.py` | 70 | **84%** |
| `test_abi.py` | `src/abi/target.py`, `src/abi/mangle.py` | 33 | **100%** |
| `test_intrinsics.py` | `src/intrinsics.py` | 21 | **100%** |
| `test_cpp_expressions.py` | `src/cpp_ir/expressions.py` | 66 | **96%** |
| `test_cpp_expressions_branches.py` | `src/cpp_ir/expressions.py` 分支补充 | 41 | **98%**（分支） |
| `test_cpp_types.py` | `src/cpp_ir/cpp_types.py` | 24 | **100%** |
| `test_cpp_nodes.py` | `src/cpp_ir/nodes.py` | 34 | **98%** |
| `test_cpp_emitter.py` | `src/cpp_ir/emitter.py` | 38 | 76%* |
| `test_cpp_emitter_io.py` | `src/cpp_ir/emitter.py` | 46 | 76%* |
| `test_cpp_validation.py` | `src/cpp_ir/validation.py` | 20 | **96%** |
| `test_symbol_table.py` | `src/symbol_table.py` | 28 | **89%** |
| `test_hir_serialize.py` | `src/hir/serialize.py` | 13 | **94%** |
| `test_emit_pass.py` | 原有（emitter） | 7 | — |

\* emitter 两个测试文件合计覆盖率 76%。

---

## 覆盖率明细

### 纯函数层（本次目标）— 语句全部 ≥ 84%，分支大部分 ≥ 81%

| 模块 | 语句覆盖 | 分支覆盖 | 状态 |
|------|----------|----------|------|
| `abi/mangle.py` | 100% | 100% | ✅ 全覆盖 |
| `abi/target.py` | 100% | 100% | ✅ 全覆盖 |
| `cpp_ir/cpp_types.py` | 100% | 99% | ✅ |
| `intrinsics.py` | 100% | 100% | ✅ 全覆盖 |
| `cpp_ir/nodes.py` | 98% | 97% | ✅ |
| `cpp_ir/validation.py` | 96% | 95% | ✅ |
| `cpp_ir/expressions.py` | 98.6% | **98%** | ✅（分支补充后提升） |
| `hir/serialize.py` | 94% | 93% | ✅ |
| `lexer/lexer.py` | 90% | 87% | ✅ |
| `symbol_table.py` | 89% | 84% | ✅ |
| `type_mapping.py` | 84% | 81% | ✅ |
| `cpp_ir/emitter.py` | 76% | 73% | 🟡 较高 |

### 未覆盖区域（已知）

| 模块 | 覆盖率 | 原因 |
|------|--------|------|
| `cpp_ir/transform.py` | 0% | 与 lowering/passes 强耦合，需构造完整 PassContext |
| `cpp_ir/analysis.py` | 17% | 依赖 HIR 节点，需跨层 fixture |
| `abi/call_lowering.py` | 13% | 依赖完整调用图分析 |
| `abi/calling.py` | 35% | 部分函数依赖 LowerContext |
| `abi/types.py` | 61% | 部分类型分析逻辑 |
| `src/passes/*` | 平均 20% | Pass 依赖完整 PassContext，属 lowering 层 |
| `src/parser/*` | 0% | 4757 行，需按语法类别拆分测试 |
| `src/lowering/*` | 0% | 需构造 LowerContext fixture |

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

---

## 测试中发现的问题

### 1. CppIR 序列化 round-trip 不完整 🟡
**位置：** `src/cpp_ir/nodes.py:587`（`_dataclass_from_dict`）  
**现象：** `CppStatement.from_dict()` 仅重建顶层语句类和嵌套 CppStatement 子类，而嵌套的 `CppType`、`CppExpression`、以及 `CppCase`/`CppElsewhere`/`CppForallIndex` 等非 Statement dataclass 反序列化后变成**普通 dict**。  
**影响：** 若任何生产路径依赖 `from_dict` 重建的 IR 树进行二次处理（如 emitter 调用 `.render()`），会遇到 AttributeError。当前生产流程不反序列化 IR（HIR 同理，见 `hir/serialize.py` 的 stub 设计），所以**无实际触发路径**，但作为序列化基础设施存在隐患。  
**测试文档化：** `test_cpp_nodes.py` 中明确断言了这一行为（`isinstance(n.cond_obj, dict)`）。

### 2. `emit_common_blocks_header` 复杂路径未覆盖
emitter 76% 覆盖率中剩余的空区主要是 `_emit_inquire`（多 specifier 组合）、`_emit_where` 内部嵌套、common header 的复杂布局。这些是低频路径，按需补充。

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
