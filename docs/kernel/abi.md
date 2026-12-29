# ALForce 内核设计文档 — ABI 层（调用约定 / 名字修饰 / 参数包装）

> **架构已更新**：当前主线已合入 `.f2cmod` 跨文件模块接口摘要（`src/alforce/hir/f2cmod.py`）、`abi/gfortran_vtab.py` 虚表顺序探测、`_call_slot_{state,optional,adapt,abi}.py` 正交实参降维与 `EmitPass` 会话级 `F2C_MIXED_BUILD` 门控；下文中提及的历史模块 `call_hir.py` / `unit_hir.py` / `blockdata.py` 现已对应为 `src/alforce/lowering/bound_call.py`、`src/alforce/lowering/bound_unit.py` 与 `src/alforce/passes/storage_lifecycle_plan.py`。

## 0. 双向二进制兼容 ABI 与 `F2C_MIXED_BUILD` 混编链接拓扑

ALForce 在调用约定、符号修饰、描述符内存布局、虚表槽位顺序和运行时链接方式五条轴线上实现 Fortran ↔ C++17 双向零胶水二进制兼容：

```mermaid
flowchart TB
    subgraph PY_ABI["编译期 ABI 单一权威 (src/alforce/abi/)"]
        TARGET["abi/target.py (AbiTarget)\nCXX_KEYWORDS + glibc 冲突转义\nF2C_ABI_PROC / F2C_ABI_MODULE / MAIN__"]
        CALLING["abi/calling.py + call_lowering.py\nvoid* 传参约定 / 隐藏 CHARACTER 长度槽\nBIND(C) 裸 C 边界 / VALUE 入口拷贝"]
        VTAB["abi/gfortran_vtab.py\nprobe_vtab_binding_orders()\n向参考 gfortran .mod 探测 TBP 虚表槽位序"]
    end

    subgraph CPP_MACRO["C++17 头文件 ABI 映射 (runtime/abi_mangle.h)"]
        MANGLE["链接符号宏\ngfortran: name_ / __mod_MOD_name / __asm__ _F.mod_MOD_v\nifort: name_ / mod_mp_name_"]
        CONVS["目标差异收敛\n延迟可分配字符: gfortran (char**, size_t*) vs ifort 48B 描述符\nLOGICAL .TRUE.: gfortran=1 vs ifort=-1\nCONTAINS 闭包跳板: proc_stubs + proc_pool[256] + proc_scope"]
    end

    GATE{"EmitPass 会话级门控\nemitter.py:L74-105\nsession_has_program 与\nhas_native_external_modules"}

    PURE["纯 C++ 可执行链接 (未定义 F2C_MIXED_BUILD)\n已转译 PROGRAM + 无磁盘原生模块\nFortran 运行时符号保持 weak 判空跳过\n启用 UnitInfo 格式化纯追加快路径"]

    MIXED["混编可执行链接 (#define F2C_MIXED_BUILD)\n原生 Fortran PROGRAM 或存在磁盘原生模块\n1. C++ <-> Fortran 双向调用 / COMMON 共享 / dope vector 别名\n2. ifort 静态 libifcore.a 强引用 for_inquire/flushqq_/__msportlib_d_fseek_i8\n3. 激活 detail/fortran_io_bridge.h 双连接 I/O 位置同步"]

    PY_ABI --> CPP_MACRO
    CPP_MACRO --> GATE
    GATE -->|"纯 C++ 会话"| PURE
    GATE -->|"混编会话"| MIXED
```

> 读者假定：**完全不了解本项目**。
> 纪律：本文所有事实来自**代码本身**（类/字段定义、函数体、分支、常量表、字面量表、C++ 宏展开）。
> docstring / 注释仅用于定位，不作为事实依据；凡只能靠注释支撑的结论标注「注释云云，代码未证实（注释云云，代码未证实）」；
> 代码与注释矛盾时以代码为准并显式标注。每条论断附 `相对路径:行号`。
> 无法从代码确定处写 `待确认`。

**本文与其他内核文档的分工**

| 文档 | 覆盖 |
|---|---|
| [`symbols-and-types.md`](symbols-and-types.md) | 符号表、`HirSymbol`、`FortranType`、C++ 类型 IR、`src/type_mapping.py` 的**类型**映射（另一作者，本文只引用不重复） |
| **本文 `abi.md`** | ABI 层的**行为**：`AbiTarget` 名字修饰、`calling.py` 传参/返回约定、`call_lowering.py` 调用点包装、`arg_classes.py` 类别词表、`names.py`/`types.py` 常量与帮助函数、`runtime/abi_mangle.h` C++ 侧对照 |

本文覆盖的文件：

| 文件 | 行数 | 角色 |
|---|---|---|
| `src/abi/__init__.py` | 0 | **空文件**——无任何导出（见 §1） |
| `src/abi/target.py` | 513 | `AbiTarget`（名字修饰唯一权威）+ 关键字/CLIB 保留名表 |
| `src/abi/mangle.py` | 85 | 向后兼容薄封装 + `compiler_header_macros` |
| `src/abi/calling.py` | 447 | 传参约定：`void*` 解引用块、隐藏长度槽、数组视图绑定 |
| `src/abi/call_lowering.py` | 540 | 调用点参数包装（按 `arg_abi` 分派） |
| `src/abi/arg_classes.py` | 80 | 参数 ABI 类别词表 + 守卫 |
| `src/abi/names.py` | 213 | C++ 运行时名称常量/帮助函数 |
| `src/abi/types.py` | 59 | `CppType` → C++ 源码串 |
| `src/runtime/abi_mangle.h` | 85 | C++ 侧链接器符号宏 + LOGICAL 真值表示 |
| `src/runtime/common.h` | — | `f2c_arg` 实现（§4.5） |

**层次位置（读前必知）**：`src/abi/` 是**被依赖方**——`passes/`、`lowering/`、`cpp_ir/` 都可以 import 它，它**不得**反向 import 它们（`arg_classes.py:29-31` 明述此约束，由 `tests/unit/test_layer_imports.py` 强制）。`src/abi/` 内部用**惰性 import** 打破循环（如 `calling.py:120`、`types.py:30-32`）。

---

## 1. 公共 API

`src/abi/__init__.py` 是 **0 字节空文件**（`wc -c` = 0）。因此 `src/abi/` **没有**包级导出；所有使用者都显式 import 子模块：

| 使用方（示例） | import |
|---|---|
| `src/lowering/call_hir.py:31` | `from src.abi.call_lowering import wrap_call_arg` |
| `src/lowering/call_hir.py:11`（`calling.py`） | `from src.abi.mangle import DEFAULT_TARGET` |
| `src/cpp_ir/emitter.py:34-35` | `from src.abi.mangle import compiler_header_macros`；`from src.abi.target import DEFAULT_TARGET` |
| `src/cpp_ir/expressions.py:18` | `from src.abi.target import DEFAULT_TARGET` |
| `src/type_mapping.py:1061` | `from src.abi.types import type_to_string` |

**「公共 API」实际等于各子模块的模块级符号**，其中真权威是 `target.py:DEFAULT_TARGET`（`AbiTarget` 单例），被 `expressions.py`、`emitter.py`、`calling.py`、`transform.py` 等直接引用。

---

## 2. `AbiTarget`（`src/abi/target.py`）

### 2.1 类与单例

- `@dataclass(frozen=True) class AbiTarget`（`target.py:377-378`）——不可变。注释云云「pipeline 启动时建一个实例、经 `PassContext` 传递」（`target.py:380-383`），**代码未证实**：`ctx` 中并无 `AbiTarget` 字段；实际是模块级单例。
- `DEFAULT_TARGET = AbiTarget()`（`target.py:511`）——**全仓库唯一的构造点**。除 `tests/unit/test_abi.py` 外，`src/`、`scripts_v2/` 中**没有任何** `AbiTarget(...)` 调用（grep 全部 `.py`）。即：**Python 侧永远用默认（gfortran）配置**；ifort 的差异不在 Python 侧（见 §2.8）。

### 2.2 全部字段（3 个）

| 字段 | 类型 | 默认值 | 含义 | 行号 |
|---|---|---|---|---|
| `name_case` | `str` | `"lower"` | 大小写策略：`"lower"` / `"upper"` / `"preserve"` | `target.py:386` |
| `name_suffix` | `str` | `"_"` | 名字后缀；注释云云「gfortran: `_`, ifort/win: `''`」 | `target.py:387` |
| `keywords` | `FrozenSet[str]` | `CXX_KEYWORDS` | C++ 关键字集合（`default_factory`） | `target.py:390` |

**注意**：`AbiTarget` **不含** `compiler`、`int_width`、`real_width` 字段。类型宽度与编译器身份**不属于** `AbiTarget`（见 §9、§2.8）。`name_case`/`name_suffix` 也**无生产消费点**（除 `mangle()` 自身与测试）：

- `name_case="upper"` → `mangle("foo") == "FOO_"`（`tests/unit/test_abi.py:24-25`）
- `name_suffix=""` → `mangle("FOO") == "foo"`（`tests/unit/test_abi.py:30`）

**「声明了但 src/ 没有任何生产点读取」** —— 这正是「一个声明了却没人读的值不是决策」：`name_case`/`name_suffix` 的可配置性目前只有测试支撑，生产路径恒为默认。

### 2.3 `mangle()` —— 唯一字面量修饰规则（`target.py:394-401`）

```
n = name.lower()   if name_case == "lower"
    name.upper()   if name_case == "upper"
    name           otherwise            # "preserve"
return n + name_suffix
```

逐条规则：

| 规则 | 内容 | 来源 |
|---|---|---|
| 大小写 | 默认**全小写**（Fortran 名字大小写不敏感） | `target.py:399-400` |
| 去空格 | **本函数不去空格**——`mangle` 只做大小写+后缀；空格处理在别处（见下） | 代码事实 |
| 后缀 | 追加 `name_suffix`，默认 `_` | `target.py:401` |
| module 前缀 | **本函数不加** module 前缀；module 走 `module_symbol()`（宏） | `target.py:415-422` |
| C++ 关键字/宏转义 | **本函数不做**；转义走 `safe_ident()` | §2.7 |
| `extern "C"` | **本函数不涉及**；由 emitter 的 `extern "C" { ... }` 块提供（`emitter.py:1217-1221, 1885-1910`） | 代码事实 |

`mangle()` 的产物是**字面量链接器符号文本**（如 `foo_`）。它被 `emitter.emit_abi_func_name`（`emitter.py:1934-1941`）调用，后者又被：`call_hir.py:671`（EXTERNAL 过程实参取址）、`call_lowering.py:240`（`_wrap_external_func`）、`common_layout.py:65-66`、`common_lowering.py:62-63`、`symbol_collector.py:198/224/238/264`、`blockdata.py:298`、`expr_hir.py:1250-1251/2082-2083` 使用。

> **「去空格」的权威位置待确认**：`mangle()` 与 `safe_ident()` 都不做空格删除。Fortran 标识符在 lexer/parser 阶段已归一到无空格小写形式（`target.py:71` 的 `hp.name.lower()`、`target.py:76` 的 `_pname`）。若强行在别处删空格，属重构，本文不改。

### 2.4 三个「符号表达式」构造器（生成宏调用，不产生字面量）

| 方法 | 返回 | 展开后（gfortran / ifort） | 行号 |
|---|---|---|---|
| `proc_symbol(name)` | `F2C_ABI_PROC(name)` | `name_` / `name_` | `target.py:403-413` |
| `module_symbol(module, name)` | `F2C_ABI_MODULE(module, name)` | `__module_MOD_name` / `module_mp_name_` | `target.py:415-422` |
| `program_entry_symbol()` | 字面量 `"MAIN__"` | `MAIN__`（两个编译器相同） | `target.py:424-433` |

设计要点（代码事实）：生成代码**委托给预处理器宏**，因此**同一份源码对每个目标编译器都成立**；宏在 `runtime/abi_mangle.h` 展开（§8）。`mangle()` 给出字面量，`proc_symbol()` 给出宏表达式——二者是**同一修饰的两种渲染**，注释明述（`target.py:406-412`）。

### 2.5 符号选择：三个方法一条优先级链

`target.py:435-445` 的注释声明「一个符号属于哪种修饰是**符号自身**的属性，不是调用点/emitter 函数/引用类的属性」。三个方法（**返回宏表达式或裸名，不返回 `name_` 字面量**）：

#### `call_symbol(name, module_name="")`（`target.py:447-456`）
CALL 到**过程**的符号：
1. `module_name` 非空 → `module_symbol(module_name, name)`（`F2C_ABI_MODULE(...)`）
2. 否则 → `proc_symbol(name)`（`F2C_ABI_PROC(name)`）

> 代码事实：BIND(C) **不在此方法内**——BIND(C) 调用降为裸 `CppFunctionCall`（`call_hir.py:451-453/582-590`），从不走 Fortran ABI 调用形式（注释同述，`target.py:449-453`）。

#### `declared_symbol(name, module_name="", is_bind_c=False, is_program=False)`（`target.py:458-472`）
过程**定义/前向声明**的符号，优先级：
1. `is_program` → `program_entry_symbol()` = `"MAIN__"`
2. `is_bind_c` → `name`（**裸 C 名**，无下划线、无 module 前缀）
3. 否则 → `call_symbol(name, module_name)`

#### `global_var_symbol(name, module_name="")`（`target.py:474-484`）
文件作用域**全局变量**的符号：
1. `module_name` 非空 → `module_symbol(...)`
2. 否则 → `name`（**裸名**）

> **关键区别**：非 module 的**过程**加下划线（`F2C_ABI_PROC`），非 module 的**变量**用**裸名**。注释明述「变量名从不做下划线修饰，那是过程约定」（`target.py:479-481`）。三个方法而非一个，正是因为这条回退**按符号种类不同**。

#### `char_len_module_symbol(module, name)`（`target.py:486-495`）
延迟长度 `ALLOCATABLE CHARACTER` module 变量的符号 → 宏 `F2C_ABI_CHAR_LEN_SYM(module, name)`。展开见 §8：gfortran 用 `asm` 标签锚定 `_F.<mod>_MOD_<name>`，ifort 退化为普通 module 符号。

### 2.6 `safe_ident()` —— 标识符转义（`target.py:497-506`）

```python
if name in self.keywords or name in CLIB_GLOBAL_FUNCTION_NAMES:
    return name + "_"
return name
```

- 命中**任一**表 → 追加一个 `_`。
- 注释云云「memoized」，**代码未证实**：`AbiTarget.safe_ident` 本体**无** `@lru_cache`；缓存只在 `mangle.safe_ident` 包装层（`mangle.py:18-25`，`@lru_cache(maxsize=65536)`）。
- **大小写敏感**：测试 `safe_ident("Class") == "Class"`（不转义，因 C++ 关键字全小写）；表内 `F2C_TRUE4`/`f2c_true4` **两种拼写都列**（`target.py:40-41`）。

### 2.7 两张保留名表

#### `CXX_KEYWORDS`（`target.py:17-42`）——`frozenset`
1. **C++ 关键字/保留字全表**（`target.py:18-32`）：`alignas`…`char32_t`，含 C++20 关键字 `concept/consteval/constinit/co_await/co_return/co_yield/char8_t` 与 `override/final/import/module/requires`。
2. **运行时全局常量名**（`target.py:33-41`）：`F2C_TRUE4/F2C_TRUE8/F2C_FALSE4/F2C_FALSE8` 及其小写拼写。理由（注释云云，代码未证实）：生成体里的 `F2C_FALSE4` 若被 Fortran 名字遮蔽，会静默解析到常量而非变量。

#### `CLIB_GLOBAL_FUNCTION_NAMES`（`target.py:351-374`）——`frozenset`，由多组派生/字面表并集而成

| 组 | 来源常量 | 行号 | 构造方式 |
|---|---|---|---|
| `<math.h>` 基名 | `_MATH_BASE` | `73-87` | 字面表 |
| math 后缀变体 | 由 `_MATH_BASE × _MATH_SUFFIXES` | `351-355` | **派生**（`f,n,s`：`f`/`l`/`f32`/`f64`/`f32x`/`f64x`/`f128`） |
| math 扩展 | `_MATH_EXT_BASE`（含 `isinf`/`isnan`） | `94-102` | 字面表 + 派生 |
| TS 18661 窄化函数 | `_NARROW_BASE` | `106-109` | 派生（`f`/`d`+`add`/`div`/`fma`/`mul`/`sqrt`/`sub`+后缀） |
| lgamma `_r` 家族 | `_LIBM_R_SUFFIX` | `112-115` | 字面表 |
| ctype | `_CLIB_CTYPE` | `119-127` | 字面表 |
| wctype | `_CLIB_WCTYPE` | `129-137` | 字面表 |
| wchar | `_CLIB_WCHAR` | `139-156` | 字面表 |
| cstdio | `_CLIB_STDIO` | `160-188` | 字面表（含 `cookie_*_function_t` typedef 名） |
| stdlib | `_CLIB_STDLIB` | `190-217` | 字面表 |
| string | `_CLIB_STRING` | `219-232` | 字面表 |
| time | `_CLIB_TIME` | `234-241` | 字面表 |
| unistd | `_CLIB_UNISTD` | `243-272` | 字面表 |
| stat | `_CLIB_STAT` | `274-280` | 字面表 |
| pthread | `_CLIB_PTHREAD` | `282-308` | 字面表 |
| C/POSIX typedef | `_CLIB_TYPES` | `314-336` | 字面表（`FILE`/`size_t`/`time_t`/`stdin`/`stdout`/`stderr`…） |
| 杂项 | `_CLIB_MISC` | `340-349` | 字面表（locale/sched/timer/select/signal + `splice`/`tee`/`vmsplice`） |

注释云云：字面组由对 `common.h` include 链的**编译探针**验证（glibc 2.39 / g++），`<wchar.h>`/`<wctype.h>`/`<pthread.h>` 组为防御性覆盖（代码未证实探针本身）。

### 2.8 何时用哪种 target（gfortran vs ifort）——**本层最重要的判别**

**结论（代码事实）**：Python 侧**只有一个** `AbiTarget`（gfortran 默认）。**编译器选择在 C++ 预处理器层完成**，不在 `AbiTarget`：

| 环节 | gfortran | ifort | 位置 |
|---|---|---|---|
| 生成文件内 `#define` | `F2C_COMPILER_GFORTRAN`、`F2C_ABI_GFORTRAN`、`F2C_FC_GFORTRAN` | `F2C_COMPILER_IFORT`、`F2C_ABI_IFORT` | `mangle.py:80-84` |
| 选择依据 | `compiler` 字符串（≠ `"ifort"` 即 gfortran 分支） | `compiler == "ifort"` | `mangle.py:80` |
| 宏展开 | `F2C_ABI_PROC → name ## _`；`F2C_ABI_MODULE → __mod_MOD_name` | `F2C_ABI_PROC → name ## _`；`F2C_ABI_MODULE → mod_mp_name_` | `abi_mangle.h:18-29` |
| LOGICAL `.TRUE.` | `1` / `1LL` | `-1` / `-1LL` | `abi_mangle.h:77-83` |
| 默认（无宏） | 同 gfortran | — | `abi_mangle.h:31-35, 73-76` |

`compiler` 来源：`file_flags.compiler` / `ctx.fortran_compiler`，默认 `"gfortran"`（`infrastructure.py:348`），由 `compile_commands.py:175` 的 `_compiler_from_argv0` 从编译命令推出。`emit_pass.py:60` 把 `file_flags.compiler` 传给 emitter；`emitter.py:1574` 调 `compiler_header_macros(compiler, int_width, real_width)` 写入 banner。

**由此得到的关键一致性问题**：

- `mangle()`（字面量 `name_`）对**非 module 过程**在两个编译器下都正确（`abi_mangle.h:19, 27` 都是 `name ## _`）。
- 但**module 过程**的 ifort 修饰是 `mod_mp_name_`，与 `mangle()` 的 `name_` **不同**。因此凡涉及 module 过程的地方必须走宏（`call_symbol`/`declared_symbol`），**不能**用 `mangle()` 字面量。
- `symbol_collector.py:198/224/238/264` 给**所有**过程（含 module 过程）设置 `cpp_name=emit_abi_func_name(uname)`（即字面量 `name_`）。这**是否**被 module 过程的渲染消费，**待确认**：真权威渲染走 `CppF2CAbiCall.render`（`expressions.py:419` 用 `call_symbol`）与 `_emit_function_name`（`emitter.py:1198-1208` 用 `declared_symbol`），二者都用宏，不用 `cpp_name`。

---

## 3. 调用约定（`src/abi/calling.py`）

模块 docstring 云「Fortran 使用 `void*` ABI：所有参数以 `void*` 指针传递」（`calling.py:4-6`）。以下逐条。

### 3.1 参数名派生（三个唯一权威）

| 函数 | 产出 | 规则 | 行号 |
|---|---|---|---|
| `param_void_ptr_name(p, used_names=None)` | `_p_<name>` | 有 `p.name` → `_p_<name>`；无名字段（alternate return `*`）→ 唯一 `_p_<i>`；重名 → 追加数字 `_p_<name><i>` | `calling.py:84-102` |
| `_safe_param_name(p)` | C++ 安全名 | 优先 `p.cpp_name`；否则 `DEFAULT_TARGET.safe_ident(p.name)` | `calling.py:105-109` |
| `hidden_len_param_name(visible_safe_name)` | `_f2c_len_<visible_safe_name>` | **唯一权威**，消费方不得自行拼 `_f2c_len_` 前缀 | `calling.py:56-68` |
| `hidden_len_safe_name(visible_safe_name)` | `_f2c_len_<visible_safe_name>_safe` | 由上一函数派生 | `calling.py:71-81` |
| `is_hidden_len_param(p)` | bool | `p.name.startswith("_f2c_len_")` | `calling.py:45-53` |

### 3.2 `needs_hidden_char_len(is_assumed_char, cpp_type)` —— 隐藏 CHARACTER 长度槽的唯一判据（`calling.py:15-42`）

返回 `True` 的情形（**逐条**）：

| 情形 | 判据 | 行号 |
|---|---|---|
| 假定长度标量 | `is_assumed_char == True` | `32-33` |
| CHARACTER 数组 | `isinstance(cpp_type, CppArrayType) and isinstance(elem, CppStringType) and elem.length > 0` | `35-41` |
| 定长 CHARACTER 标量 | `isinstance(cpp_type, CppStringType) and cpp_type.length > 0` | `42` |

**ABI 规则（代码 + 注释一致）**：每个 CHARACTER 实参后都跟一个隐藏长度槽——定长与假定长度**皆然**，CHARACTER **数组**亦然（携带**元素**长度）。注释云云此条经 gfortran `-fdump-tree-original` 验证（`calling.py:19-25`，代码未证实探针）。

> **口径区分**：`needs_hidden_char_len` 判「槽是否存在」；`is_assumed_char` 字段另判「deref 块是否走 `fstring_view` 路径」（§3.6）。两者不可互推：定长 CHARACTER 标量有槽但不是 assumed_char。

### 3.3 `expand_void_params(params)` —— 函数体开头的解引用块（`calling.py:112-143`）

返回 `(deref_lines, decl_lines)`。

1. `void_params` = `[p for p in params if p.is_void_ptr and not p.is_assumed_char]`（`122`）
2. `assumed_char_params` = `[p for p in params if p.is_assumed_char]`（`123`）
3. `decl_lines`：`is_void_ptr` → `void* _p_<name>`；否则 → `<type> <safe_name>`（`126-131`）
4. 若无 `void_params` 且无 `assumed_char_params` → **不做** deref 块，返回 `([], decl_lines)`（`134-135`）
5. 否则按**三阶段固定顺序**生成（`139-141`）：标量 deref → 数组 deref → 假定 CHARACTER deref。首行注释 `// Restore typed references from void*`（`137`）。

> **三阶段的理由**（代码事实）：标量先解引用，因为数组 deref 表达式可能引用标量（如形状参数）；`used_void_names` 集合在阶段间共享，避免 `_p_` 名重名（`138-141`）。

### 3.4 标量解引用 `_emit_scalar_derefs`（`calling.py:146-202`）

**跳过**（不生成 deref 行）：
| 条件 | 行号 |
|---|---|
| `is_void_cpp_type(p.type)`（纯 `void`） | `155` |
| 无 `p.name`（alternate return） | `157` |
| `isinstance(p.type, CppArrayType)`（数组留给阶段 2） | `159` |
| `p.is_optional`（OPTIONAL 标量可能为 `nullptr`，注释云「就地解引用」，代码未证实「就地」） | `164-165` |

**生成**：
| 属性组合 | 生成文本 | 行号 |
|---|---|---|
| `is_bind_c_byaddr` | `<T>& <safe_name> = *_p_<name>;`（`_p_x` 已是 `T*`，不再 `static_cast`） | `166-171` |
| `is_const`（INTENT(IN)） | `const <T> <safe_name> = *static_cast<<T>*>(_p_<name>);` —— **按值拷贝，非引用** | `195-198` |
| 其余 | `<T>& <safe_name> = *static_cast<<T>*>(_p_<name>);` | `199-202` |

> **INTENT(IN) 按值**：注释（`calling.py:178-194`）给出的理由是标准 F2018 15.5.2.4 禁止把 INTENT(IN) 实参传给可定义哑元，故拷贝与引用不可区分；并声称实测 `mitc_add_to_b_` 81→43 条指令。注释云云，代码未证实该测量（测量脚本 `tests/perf/perf_elem_dummy_update.f` 存在与否未在本文核实）。**这是 ABI 层唯一的「按值 vs 按引用标量」例外**，且只对 INTENT(IN) 生效。

### 3.5 数组解引用 `_emit_array_derefs`（`calling.py:320-399`）

对每个 `CppArrayType` 的 `void*` 哑元，按下列顺序择一：

| 情形 | 绑定的 C++ 类型 | 判据 | 行号 |
|---|---|---|---|
| **假定大小**（`A(LDA,*)`） | 非拥有视图；最后维 extent 强制为 `"1"` | `p.type.is_assumed_size` | `369-377` |
| **假定形状**（`A(:)`） | `f2c::array<T,N,f2c::abi>`（原生描述符镜像）的**引用** | `p.type.is_assumed_shape` | `389-395` |
| 其它（显式形状） | 走 `_arr_view_deref`（见下） | — | `397-399` |

- 假定形状绑定的类型名来自 `type_mapping.fortran_descriptor_type_name(elem, n)`（`type_mapping.py:578-590`），拼写为 `f2c::array<T, N, f2c::abi>`。deref 文本：`<desc>& <safe> = *static_cast<<desc>*>(_p_<name>);`（`calling.py:392-394`）。注释云「隐藏维数参数已取消，描述符自带形状」（`calling.py:381-388`）。
- 假定大小的最后维替换为 `1`（`calling.py:371-373`）：保留秩（`operator()` 要求 `sizeof...(I)==N`，`type_mapping.py:560-567`），末维 extent 无害。

#### `_arr_view_deref`（`calling.py:275-317`）与 `farrs_view_spec`（`calling.py:205-272`）

`farrs_view_spec(cpp_type)` 返回**编译期形状**的模板实参串（`extents + lower_bounds`），否则 `None`。它是「该哑元是否绑成 `f2c::farrs_view`」的**唯一判据**，也被 `lowering.expr_hir` 用来判断能否书写 `A(i,j)`（`calling.py:205-213`）。

**拒绝（返回 `None`）的情形**（逐条，`calling.py:243-272`）：
1. 非 `CppArrayType`（`244-245`）
2. `is_assumed_size`——末维是占位 `1`，不是真实大小（`246-247`）
3. **元素带动态 CHARACTER 长度**（`CppStringType` 且非 `deferred` 且 `length <= 0`）——该形状的**声明**根本不是数组视图，而是单个 `fstring_view`（`254-257`）
4. 秩 `< 1`（`258-259`）
5. 任一 extent 非字面整数（`_lits`，`262-267`）
6. 给了 `lower_bounds` 但非字面整数（`269-271`）

**两种 deref 形式**（`_arr_view_deref`，`calling.py:275-317`）：

| 分支 | 生成 | 行号 |
|---|---|---|
| `spec is not None` | `<farrs_view_type_name(elem,spec)> <safe>{static_cast<<elem>*>(_p_<name>)};` —— **局部对象**（非引用） | `300-307` |
| `has_non_std_lb and len(lbs)==n` | `<f2c::arr<elem,n>> <safe>(static_cast<<elem>*>(_p_<name>), std::array<int,n>{<extents>}, std::array<int,n>{<lbs>});` | `309-314` |
| 其余 | 同上但**不带** lower bounds 参数 | `315-317` |

- `farrs_view` 名字经 `names.farrs_view_type_name`（`names.py:85-96`）→ `f2c::array<T, N, f2c::ext<...>>`。
- 非拥有 `f2c::arr` 名字经 `type_mapping.arr_type_name(elem, n)`（`type_mapping.py:556-575`）。
- 注释云「BOTH 都是非拥有视图，槽位仍是 `void*`，ABI 未变」（`calling.py:293-294`）——代码属实：`decl_lines` 里槽位仍是 `void*`。

### 3.6 假定 CHARACTER 解引用 `_emit_assumed_char_derefs`（`calling.py:402-447`）

对每个 `is_assumed_char` 的 `void*` 哑元：

1. 令 `len_var = hidden_len_param_name(safe_pname)`，生成
   `f2c_i4 <hidden_len_safe_name(safe_pname)> = <len_var>;`（`calling.py:420-429`）
   ——类型名 `f2c_len_type_name()` = `"f2c_i4"`（`type_mapping.py:542-544`）。注释云旧代码的 `resolve_len(ptr, slot)` 对 `slot == -1` 调 `strlen` 的分支「在全部语料中为死码」（`calling.py:422-426`，代码未证实测量）。
2. 绑定视图（`calling.py:440-447`）：
   | 情形 | 视图类型 | 行号 |
   |---|---|---|
   | `CppArrayType` 且有 `element_type`（CHARACTER 数组） | `fstrs_view_type_name()` = `f2c::fstrs_view` | `441-442` |
   | 其余（标量 CHARACTER） | `fstring_view_type_name()` = `f2c::fstring_view` | `443-444` |
   文本：`<ty> <safe>(static_cast<char*>(_p_<name>), <hidden_len_safe_name>);`（`445-447`）

> `fstrs_view` 的语义（`type_mapping.py:530-539`）：平坦 char 缓冲 + 隐藏**元素**长度 → 1-based `jcard(i)`。

### 3.7 传参约定总表（Fortran 哑元 → C++ 形参）

| Fortran 哑元 | C++ 形参槽 | 函数体开头 | 备注 |
|---|---|---|---|
| 普通标量 | `void* _p_x` | `T& x = *static_cast<T*>(_p_x);` | §3.4 |
| INTENT(IN) 标量 | `void* _p_x` | `const T x = *static_cast<T*>(_p_x);` | **按值** `calling.py:195-198` |
| OPTIONAL 标量 | `void* _p_x` | **不解引用** | `calling.py:164-165` |
| 显式形状数组 | `void* _p_x` | `f2c::array<...> x(...)` | §3.5 |
| 假定大小数组 | `void* _p_x` | `f2c::array<...> x(...)`，末维=1 | `calling.py:369-377` |
| 假定形状数组 | `void* _p_x` | `f2c::array<T,N,f2c::abi>& x = *static_cast<...>(_p_x);` | `calling.py:389-395` |
| CHARACTER 标量/数组 | `void* _p_x` + `f2c_i4 _f2c_len_x` | `f2c::fstring_view x(...)` 或 `f2c::fstrs_view x(...)` | §3.6 |
| BIND(C) VALUE | `<T> x`（**非** void*） | 无（直接用 x） | `unit_hir.py:81,85` |
| BIND(C) 非 VALUE | `<T>* _p_x`（**非** void*） | `T& x = *_p_x;` | `calling.py:166-171` |

### 3.8 返回值约定

| 返回类型 | 机制 | 行号 |
|---|---|---|
| 标量（INTEGER/REAL/LOGICAL/COMPLEX） | **C++ 按值返回**；`ret_type = hu.return_type` | `unit_hir.py:256-258`；`emitter.py:1155-1157`（`return func.name;`，函数名即返回变量） |
| 备用返回（alternate return） | 返回 `f2c_i4`（`F2C_INTEGER_CTOR`） | `unit_hir.py:259-260` |
| CHARACTER*(*) | 返回 `void`；**隐藏结果缓冲 + 长度**作为**前两个**参数 | `unit_hir.py:211-225, 261-262` |
| 数组值函数 | 返回 `void`；**隐藏结果槽**作为**第一个**参数 | `unit_hir.py:230-234, 261-262` |

隐藏返回参数的**前置**规则：`hidden_ret_params` 把 `{_ret_<name>_, _f2c_len__ret_<name>_, _f2c_array_result_}` 移到参数列表**最前**，保持其相对顺序（gfortran 顺序：`retbuf, retlen, <visible>, <hidden lengths>`）（`unit_hir.py:235-247`）。数组结果槽名 `_f2c_array_result_`，`void*` 展开后为 `_p__f2c_array_result_`（`unit_hir.py:226-234`）。调用点侧在**第一个**实参位补隐藏槽：`assumed_char_returns` 分支（`expr_hir.py:4170-4177`，`_lower_char_ret_call` 在 4172）与数组值分支 `_lower_array_ret_call`（`expr_hir.py:4178-4181`，实现自 4020 起）。

运行时侧类型名：`names.result_slot_name(elem, rank)` → `f2c::result_slot<T,N>`（`names.py:119-129`）；`type_mapping.array_result_type_name` → `f2c::array_result<T,N>`（`type_mapping.py:608-615`）。

---

## 4. 调用点包装（`src/abi/call_lowering.py`）

模块定位：注释云「本模块是**唯一**知道如何为调用约定包装已降级表达式的地方」（`call_lowering.py:4-7`）。

### 4.1 `wrap_call_arg(...)` 签名与返回（`call_lowering.py:55-97`）

```python
wrap_call_arg(abi, arg_expr, ea=None, temp_counter=0, char_len=0,
              is_raw_ptr=False, is_descriptor_view=False, is_bare_c_array=False,
              callee_is_assumed_char=False, is_const_lvalue=False,
              is_substr_lvalue=False, declared_cpp_type=None,
              int_width=4, real_width=4)
  -> (wrapped_expr, extra_stmts, new_temp_counter, second_arg)
```

参数含义（代码 + 注释）：

| 参数 | 含义 | 行号 |
|---|---|---|
| `abi` | `arg_classes.ARG_ABI_CLASSES` 之一 | `64,71-72` |
| `char_len` | 分类器给的实参元素长度（>`0` 才产生隐藏长度） | `212,361-367` |
| `is_raw_ptr` | 假定大小实参的**标记**（注释云此标记保留但其「已是裸 `T*`」的含义已废） | `79-82` |
| `is_descriptor_view` | 原生描述符 → 取址用 `.base()` | `83-84,174-175` |
| `is_bare_c_array` | 裸 C 数组视图（无 `.data()`）→ 用数组名本身 | `84-85,179-180` |
| `callee_is_assumed_char` | 被调哑元是 CHARACTER（定长/假定长度皆真） | `85-88` |
| `is_const_lvalue` | 实参是 `const T&` 别名（INTENT(IN)/PARAMETER） | `88-90` |
| `declared_cpp_type` | 调用方**自己**声明的实参类型，数组分类时**优先于**符号表 | `90-93` |

### 4.2 `abi` 分派逐条（`wrap_call_arg` 主体 `101-234`）

| `abi` 值 | 生成 | 行号 |
|---|---|---|
| `char_star` | 委托 `_wrap_char_star`（§4.3） | `101-106` |
| `char_star_null` | 委托 `_wrap_char_star_null`（§4.4） | `107-108` |
| `omitted` | 字面量 `nullptr`，**占位**（不得包 `f2c_arg`，否则取到 null 左值的地址≠null）；隐藏长度为 0 | `109-116` |
| `scalar` | `is_const_lvalue` 或**字面量**实参 → `CppF2CArg`；否则 → `CppAddrOf` | `117-135` |
| `array` | 见下 | `136-213` |
| `external_func` | `_wrap_external_func` → `reinterpret_cast<void*>(&<mangle(name)>)` | `214-215, 237-244` |
| `external_dummy` | `_wrap_external_dummy` → 直接传 `void*` 形参 `_p_<name>` | `216-218, 247-250` |
| `literal` | 先 `pack_descriptor_slice`（原生描述符的非连续段需 copy-in），再 `CppF2CArg` | `219-225` |
| 其它（已知但无臂） | `require_arg_abi(abi)` + `raise AssertionError`（**不落默认**） | `226-234` |

**`array` 分支内部优先级**（`call_lowering.py:136-213`）：
1. `declared_cpp_type` 是**数值基本类型**（`is_numeric_fundamental_cpp_type`）→ `CppAddrOf(inner=arg_expr)`（该名字的声明就是 `T name`，`&name` 即 Fortran 传的指针，无 `.data()`）（`149-151`）
2. `is_descriptor_view` → `CppMethodCall(target, "base", [])`（`174-175`）
3. `is_bare_c_array` → 数组名本身（退化为数据指针）（`179-180`）
4. 否则 → `CppF2CArg(inner=arg_expr, ...)`（**不是**裸 `.data()`，为剥离 const 限定）（`203-204`）
5. `second_arg`：`char_len > 0` → `CppLiteral(str(char_len))`，否则 `None`（`212`）

**`scalar` 分支要点**：
- `is_const_lvalue`（INTENT(IN) 哑元转发 / PARAMETER）→ `CppF2CArg`（运行时 const-safe 适配器，剥离 cv）（`125-126`）
- 实参降为 `CppLiteral`（USE 导入的 module PARAMETER 内联）→ `CppF2CArg`（`&1.0E0` 不可编译；`f2c_arg` 物化临时量）（`133-134`）
- 其余 → `CppAddrOf`（`135`）

### 4.3 CHARACTER 实参 `_wrap_char_star`（`call_lowering.py:253-309`）

分派顺序：
1. **已是 `void*` 转换**（COMMON CHARACTER 成员）：直接传；若 `declared_cpp_type` 是定长 `CppStringType` 且 `length>0`，补该长度的字面量，否则 `second_arg=None`（`280-288`）
2. **简单变量或数组元素**（`_is_simple_var(ea)` / `_is_array_elem_var(ea)`）→ `_wrap_char_star_lvalue`（`289-294`）
3. **可寻址变量子串**（`is_substr_lvalue and not is_const_lvalue`）→ `_wrap_char_star_substr`；返回 `None` 时**跌落到**临时拷贝（`295-308`）
4. 其余 → `_wrap_char_star_temp`（`308-309`）

#### `_wrap_char_star_lvalue`（`call_lowering.py:312-382`）

包裹形式（`321-347`）：

| 属性 | wrapped | 行号 |
|---|---|---|
| `is_bare_c_array` | 数组名本身 | `321-328` |
| `is_descriptor_view` | `.base()` | `329-338` |
| `is_const_lvalue` | `CppF2CArg` | `339-345` |
| 其余 | `CppDataRef`（`.data()`） | `346-347` |

隐藏长度 `second_arg`（`351-382`）：
- `char_len <= 0 and not callee_is_assumed_char` → `None`（非 CHARACTER 实参，无隐藏长度）（`361-362`）
- `char_len > 0` → 字面量 `str(char_len)`（定长哑元用实参元素长度）（`363-367`）
- 否则若是简单变量 → `<safe_name>.size` 函数调用（`368-372`）
- 否则若是数组元素 → 元素视图 `.size()` 方法调用（`373-381`）

> 规则（代码事实）：**隐藏长度槽由实参自身的类型决定**，与哑元声明无关——隐式接口按位置传参，错位/多余的 CHARACTER 实参**仍带槽**（`call_lowering.py:355-360`）。

#### `_wrap_char_star_substr`（`call_lowering.py:385-440`）

把可寻址子串按引用传递（写回父存储）。拒绝返回 `None` 的情形：非 `CppSubstringRef`、是字符数组切片（`is_char_array`）、或 `hi is None`（`s(lo:)` 无长度）（`414-422`）。

长度：常量界 → 字面量 `hi-lo+1`（`427-433`）；变量界 → `CppBinaryOp(hi - lo, + , 1)`（`434-438`）。包裹：`replace(arg_expr, address_mode=True)`（`439`）。

#### `_wrap_char_star_temp`（`call_lowering.py:453-490`）

物化临时量 `_f2c_cat_<tc>`：
- `char_len > 0 or isinstance(arg_expr, CppStringLiteral)` → `CppVarDecl(auto, <fstring_type_name(char_len)>(arg_expr))`；`second_arg = str(char_len)`（若 `callee_is_assumed_char or char_len>0`）（`461-480`）
- 否则（未知长度，如 TRIM/子串）→ `CppVarDecl(auto, arg_expr)`；`second_arg = <temp>.size`（`481-488`）
- `wrapped = CppDataRef(CppVariableRef(temp_name))`（`489`）

### 4.4 `char_star_null`（`call_lowering.py:493-508`）

非 CHARACTER 标量传给 CHARACTER*(*) 哑元（NASTRAN「传 0 当空串」）：生成 `void* _f2c_cat_<tc> = nullptr;`，`wrapped = _f2c_cat_<tc>`，`second_arg = "0"`（`504-508`）。

### 4.5 `CppF2CArg` 渲染与运行时 `f2c_arg`

`CppF2CArg`（`expressions.py:168-~250`）在渲染时按内部表达式**加宽**（write 型文本名，故需 `int_width`/`real_width`）：

| 内部表达式 | 渲染 | 行号 |
|---|---|---|
| 纯整数字面量表达式 | `f2c_arg(f2c_i<W>(<e>))` | `187-189` |
| 裸 LOGICAL 字面量 | `f2c_arg(F2C_TRUE<W>/F2C_FALSE<W>)` | `198-201` |
| 复合 LOGICAL 字面量 | `f2c_arg(f2c_l<W>(<e>))` | `202-203` |
| 关系表达式（Fortran LOGICAL / C++ bool） | `f2c_arg(f2c_l<W>(<e>))` | `224-226` |
| DOUBLE PRECISION 字面量 | `f2c_arg(f2c_r8(<e>))` | `228-229` |
| FLOAT 字面量 | `f2c_arg(f2c_r<W>(<e>))` | `230-231` |
| 其余 | `f2c_arg(<e>)` | `232` |

运行时 `f2c_arg`（`common.h:1076-1160`）三个重载：
1. C 字符串（`const char*`/`char*`）→ 字符数据的地址（`common.h:1118-1127`）
2. 有 `data()` 成员的容器（`f2c_has_data_ptr`）→ `val.data()`（`common.h:1149-1155`）
3. 其余标量 → `&val`（临时量生存期到完整表达式末尾，即调用结束）（`common.h:1135-1143`）

### 4.6 `pack_descriptor_slice`（`call_lowering.py:29-52`）

`CppSliceRef` 且 `descriptor_slice` 为真 → `CppMethodCall(to_arr)`（物化连续临时量，Fortran 对非连续段的 copy-in）；其它一律原样返回。注释云「键在 `descriptor_slice` 而非 `module_name`」（曾因键错导致 `farrs` 视图被误拷贝，写回丢失，`gap_module_array_slice_out_arg`）（`43-48`，代码事实以 `isinstance + .descriptor_slice` 为准）。

---

## 5. 参数类别词表（`src/abi/arg_classes.py`）

`ARG_ABI_CLASSES`（`arg_classes.py:39-48`）—— **8** 个字符串，每个附行内注释：

| 类别 | 含义（注释） |
|---|---|
| `array` | 整数组/数组元素按指针传 |
| `char_star` | CHARACTER 实参：数据指针 + 隐藏长度 |
| `char_star_null` | 非 CHARACTER 实参 → CHARACTER*(*) 哑元：null + 0 |
| `external_dummy` | EXTERNAL 哑元：指向调用方过程实参的指针 |
| `external_func` | 外部 FUNCTION：`reinterpret_cast<void*>(&fn)` |
| `literal` | 物化临时量（无可寻址存储） |
| `omitted` | OPTIONAL 哑元被省略：**在其槽位**放裸 `nullptr` |
| `scalar` | 普通标量：取地址 |

- `MIN_ARG_ABI_CLASSES = 8`（`arg_classes.py:56`）—— 下界字面量，防止集合被截断后**自洽通过**。
- `is_known_arg_abi(name)`（`59-61`）、`UnknownArgAbiClass`（`64-71`）、`require_arg_abi(name)`（`74-80`，不在集合则抛）。

**生产者/消费者**：类别由分类器 `passes/call_abi_classifier.py` 产生并写入 `HirCallArg.arg_abi`（该 pass 在 `_classify_arg` 里返回字符串，`call_abi_classifier.py:257-298`），另有 `omitted` 由 `lowering/call_hir.py` 的占位产生（`arg_classes.py:5-9` 注释；占位见 `call_hir.py:556-564` 的 `_empty_arg_abi`）。消费者是 `call_lowering.wrap_call_arg`（§4.2）。**守卫**：`tests/unit/test_abi_class_authority.py` 用 AST+反射双向断言生产集==消费集==本集合，并钉下界（`arg_classes.py:24-27` 注释云）。

### 5.1 分类器判据逐条（`src/passes/call_abi_classifier.py`）

| 输出类别 | 判据 | 行号 |
|---|---|---|
| `scalar` | `expr is None`；或 FUNCTION 名出现在自身体（返回变量）；或名字是本单元已声明变量/哑元/局部引用；默认回退 | `259-260, 282-283, 287-288, 297-298` |
| `literal` | `HirLiteral` 或**非** `HirVariable` 的表达式 | `267-269` |
| `external_func` | `sym.is_external` 且名字**不在**当前哑元集；或 `name in unit_names` 且非自身/非本单元变量 | `275-289` |
| `external_dummy` | `sym.is_external` 且名字**在当前哑元集**（函数指针哑元） | `276-279` |
| `array` | `sym.is_array` | `291-295` |
| `char_star` | 见 §5.2 | `262-265` |
| `char_star_null` | 位置 `i` 在 `ac_set`（假定长度哑元）且实参**确定非** CHARACTER | `305-312` |

### 5.2 `_classify_char_arg`（`call_abi_classifier.py:300-351`）逐条

| 情形 | 返回 | 行号 |
|---|---|---|
| `i in ac_set`（哑元假定长度 CHARACTER）且实参确定非 CHARACTER | `char_star_null` | `305-312` |
| `i in ac_set` 其余 | `char_star` | `312` |
| `declared_char_len > 0` 且实参非 `HirVariable`（如子串） | `char_star` | `315-316` |
| `declared_char_len > 0` 且实参是 CHARACTER 表达式 | `char_star` | `328-330` |
| `declared_char_len <= 0`、非 CHARACTER **数组**实参、实参是 CHARACTER 表达式 | `char_star`（错位隐式接口） | `347-350` |
| 其余 | `None`（非 char 情形，交回 `_classify_arg`） | `351` |

辅助判据：`_is_char_array_arg`（`353-375`，符号 `is_array` + `CppArrayType` + 元素是 `CppStringType`）；`_is_character_expr`（`377-398`，字面量看 `lit_type=="CHARACTER"`，变量/数组元素查符号表，其余看 `cpp_type`）；`_is_non_character_arg`（`400-427`）；`_get_char_len`（`429-468`，优先哑元声明长度，否则实参语义类型 `cpp_type`，字面量数引号内字符数，HOLLERITH 取 `nH` 的 n）。

`HirCallArg.char_len` 的写入：仅当类别为 `char_star`，或类别为 `array` 且实参是 CHARACTER 数组（`char_star` 用实参自身长度、`array` 用元素长度）时设置（`call_abi_classifier.py:223-249`）。

---

## 6. 调用点编排（`src/lowering/call_hir.py`）—— 「按被调方语言包装」

> **重要更正**：**本仓库没有**显式的「被调方语言」分派字段（无 `callee_language` / `is_native` 之类；grep `src/lowering/`、`src/abi/` 无命中）。所谓 Fortran↔Fortran / Fortran↔C++ / mixed_build 的区别，落在**三个不同的机制**上：

### 6.1 机制一：符号修饰（Fortran ABI 过程）
- 普通调用 `_build_call_expr` 末尾 → `CppF2CAbiCall(name, args, mod_name)`（`call_hir.py:467-468`）。
- `CppF2CAbiCall.render` 用 `DEFAULT_TARGET.call_symbol(name, mod_name)` → `F2C_ABI_PROC(name)` / `F2C_ABI_MODULE(mod,name)`（`expressions.py:410-419`）。
- **定义**侧 `_emit_function_name` 用 `declared_symbol`（`emitter.py:1198-1208`）。两侧共用 `declared_symbol`/`call_symbol`，故此机制对「被调方是转换后的 C++ 单元」与「被调方是原生 Fortran 对象」**同一拼写**——宏在编译该单元时展开为目标编译器符号。

### 6.2 机制二：BIND(C) / INTERFACE 过程 → 裸 C 调用（**不走** Fortran ABI）

四个入口先判 `name in ctx.interface_map`：
- `lower_call`（CALL 语句）：`call_hir.py:582-590`
- `_build_call_expr`（表达式/内部）：`call_hir.py:451-453`
- `expr_hir._lower_user_call`（函数调用表达式）：`expr_hir.py:4135-4143`

行为：`c_name = ctx.bind_c_interface_names.get(name, name)`；逐个实参 `lower_expr(inner)` **裸**降级（无 `f2c_arg`、无取址）；返回 `CppFunctionCall(name=c_name, args=bare)`（`call_hir.py:583-590`；`expr_hir.py:4139-4143`）。

BIND(C) **定义**侧（`unit_hir.py:80-90`）：
- `is_value = hu.is_bind_c and hp.is_value` → `is_void_ptr=False`（按值）
- `is_bind_c_byaddr = hu.is_bind_c and not hp.is_value` → 形参为 `<T>* _p_x`，deref 为 `T& x = *_p_x;`（§3.4）
- `func_name = name.lower()`（裸 C 符号，无下划线/无 module 前缀）（`unit_hir.py:268-272`）

BIND(C) **前向声明**：`forward_decls.py:224-240` 为 INTERFACE 过程构造精确 C 签名 `void <csym>(<arg_tys>);`，`arg_tys` 取自 `bind_c_interface_params`（`p[1]`，即 parser 记录的 `cpp_type_str`，如 `f2c_i4`）；无参数类型信息则**跳过声明**而不猜（`forward_decls.py:229-238`）。`emit_fwd_decl` 渲染 BIND(C) 参数：VALUE 或非 void* → `<T> <name>`；否则 `<T>* <name>`（`emitter.py:1964-1998`）。

**parser 侧 `bind_c_params` 构造**：`parser.py:1889-1969`（`_parse_interface_bind_c_decl`）——匹配 `INTEGER/REAL/CHARACTER/LOGICAL [(kind)] [attrs] :: name`，只收 `INTEGER/REAL/LOGICAL`（CHARACTER 返回 `None`，未支持，`parser.py:1966-1968`），返回 `(name, "f2c_i<k>"|"f2c_r<k>", is_value)`。

### 6.3 机制三：`mixed_build` —— 影响**派生类型布局**与**运行时宏**，不影响调用包装

- `ctx.mixed_build`（`infrastructure.py:192`）由 `module_use_pass.py:103` 置位：会话中**无**任何 PROGRAM 单元被转换即 True（`module_use_pass.py:78,103`）；子单元也可单独置 True（`module_use_pass.py:1467`）。
- 消费点（**非**调用包装）：`type_mapping.py:1078`（derived-type 的 ALLOCATABLE 数组成员在 mixed_build 下用 `f2c::fortran_array` 描述符镜像，而非 `f2c::arr`，以保证字节布局与原生编译器一致）。
- 生成文件宏 `F2C_MIXED_BUILD`：会话**无** PROGRAM 时每个库单元写 `#define F2C_MIXED_BUILD`（`emitter.py:1576-1599`）。
- **结论**：调用点的实参包装（`wrap_call_arg`）**不看** `mixed_build`；它恒按 Fortran `void*` ABI 包装（BIND(C) 除外，走 §6.2）。

### 6.4 `_build_call_args` 的参数槽装配（`call_hir.py:237-373`）

1. 逐实参：降级表达式 → 取 `arg_abi`/`char_len` → 计算 `is_raw_ptr`/`is_descriptor_view`/`is_bare_c_array`/`declared_cpp_type`/`callee_is_assumed_char`/`is_const_lvalue`/`is_substr_lvalue`（`250-279`）。
2. **假定形状被调哑元**特判（`288-347`）：实参是描述符视图 → 传其地址（`CppAddrOf`）；否则构造 `f2c::array<T,N,f2c::abi>::from_contiguous(data, {dims}, {lbs})` 临时量，传其地址。**替代**常规数组包装（`280-288`）。
3. 否则调 `wrap_call_arg(...)`（`349-358`），收集 `extra_stmts`；`second` 非空时：被调**无**签名（未知）→ 把长度强制转换 `void*`（回退前向声明把每个槽都当 `void*`），否则追加到 `hidden_args`（`362-369`）。
4. **隐藏长度统一追加到可见实参之后**：`call_args.extend(hidden_args)`（`371-372`）。这定义了「可见槽在前、隐藏长度槽在后」的 ABI 顺序。
5. `is_const_lvalue`（`266-279`）：`abi in ("scalar","char_star")` 且名字是变量时，若符号 `intent == "IN"` **或** `is_parameter` 为真 → True。

### 6.5 缺参补齐 `_pad_call_args`（`call_hir.py:388-438`）

- 有被调签名时：可见缺参补 `nullptr`（`_NULLPTR`，`call_hir.py:38`），隐藏长度缺参补 `0`（`_NULLPTR` 不能用于 `f2c_i4` 槽）；补齐到**调用点各分量最大值**（`visible = max(声明可见数, 调用点最大可见数)`，`hidden` 同理）（`392-429`）。
- 未知被调：按 `ctx.call_arg_counts` 补 `nullptr`（`430-438`）。

被调**定义**侧与之对称：`unit_hir.finalize_params`（`unit_hir.py:140-203`）按调用点最大值补 `void*` 槽（插在尾部隐藏长度**之前**）与 `f2c_len` 槽（追加在**最末**），并把尾部隐藏长度槽 `default_value = "-1"`（`unit_hir.py:198-202`，赋值在 200）。

### 6.6 其它调用形态

| 形态 | 实现 | 行号 |
|---|---|---|
| 空参调用 | `_empty_call_stmt` | `call_hir.py:375-386` |
| 零参但哑元全 OPTIONAL | 仍走 `_pad_call_args` 补 `nullptr` | `call_hir.py:620-633` |
| EXTERNAL/函数指针哑元 | `CppFunctionPtrCall(ptr_name=_p_<name>, ...)` | `call_hir.py:454-463` |
| CONTAINS 内部过程 | 直接 `CppFunctionCall(name)`（无 ABI 修饰） | `call_hir.py:464-466` |
| 备用返回 | `_build_alt_return_stmts`（返回 `f2c_i4`，按序号 `goto`） | `call_hir.py:470-488` |
| 关键字实参 | `_apply_keyword_args`（按被调哑元名重排） | `call_hir.py:501-569, 612-614` |
| ELEMENTAL | `_lower_elemental_call`（包 `f2c::ido`） | `call_hir.py:597-600` |

---

## 7. `names.py` / `types.py` 逐条

### 7.1 `names.py` —— C++ 运行时名称常量（`names.py:1-8`：不 import `type_mapping`/`cpp_ir`）

| 常量/函数 | 值/产出 | 行号 | 备注 |
|---|---|---|---|
| `F2C_ARG_WRAPPER` | `"f2c_arg"` | `12` | |
| `F2C_INTEGER_CTOR` | `"f2c_i{w}"` | `18` | **模板**，只能由 `CppFundamentalType` 消费（用 `size` 替换 `{w}`） |
| `F2C_REAL_CTOR` | `"f2c_r{w}"` | `22` | 同上 |
| `F2C_DOUBLE_CTOR` | `"f2c_r8"` | `23` | 定值 |
| `F2C_LOGICAL_CTOR` | `"f2c_l{w}"` | `24` | 模板 |
| `F2C_PTR_INT` | `"f2c_ptr_int"` | `25` | `intptr_t` |
| `int_cast_type_name(w)` | `"static_cast<f2c_i{w}>"` | `28-36` | |
| `real_cast_type_name(w)` | `"static_cast<f2c_r{w}>"` | `39-48` | |
| `complex_ctor_name(is_double)` | `"f2c_c16"` / `"f2c_c8"` | `51-59` | |
| `default_int_type_name(w)` | `"f2c_i{w}"` | `62-72` | 文本构建用 |
| `default_real_type_name(w)` | `"f2c_r{w}"` | `75-77` | |
| `default_logical_type_name(w)` | `"f2c_l{w}"` | `80-82` | 跟随 INTEGER |
| `farrs_view_type_name(elem, spec)` | `"f2c::array<{elem}, {rank}, f2c::ext<{spec}>>"` | `85-96` | `rank = len(parts)//2` |
| `farrs_type_name(elem, spec)` | `"f2c::array<{elem}, {rank}, f2c::ext<{spec}>, f2c::own>"` | `99-116` | 拥有版 |
| `result_slot_name(elem, rank)` | `"f2c::result_slot<{elem}, {rank}>"` | `119-129` | |
| `logical_literal_name(w, val)` | `"F2C_TRUE{w}"` / `"F2C_FALSE{w}"` | `132-142` | 按**宽度**命名（4/8 字节是不同 ABI 类型） |
| `F2C_INTEGER_NAME` | `"f2c_i4"` | `154` | 宽度未知时的回退 |
| `F2C_REAL_NAME` | `"f2c_r4"` | `155` | |
| `F2C_LOGICAL_NAME` | `"f2c_l4"` | `156` | |
| `range_type_name()` | `"f2c::range"` | `159-172` | |
| `open_section_arg(lo, hi)` | `"f2c::sec::all"` / `upto(hi)` / `from(lo)` / `"{lo, hi}"` | `175-200` | 4 种 triplet |
| `as_logical_fn_name()` | `"f2c::as_logical"` | `203-213` | LOGICAL*1/2/16 列表输出标记 |

### 7.2 `types.py` —— `type_to_string(t)`（`types.py:23-55`）

逐分支（**这是 emitter 与 IR 共用的唯一类型打印函数**）：

| `CppType` | 产出 | 行号 |
|---|---|---|
| `CppFundamentalType` | `t.name` | `33-34` |
| `CppStringType`（`deferred`） | `fstring_dyn_type_name()` = `f2c::fstring_dyn` | `35-37` |
| `CppStringType`（定长） | `fstring_type_name(t.length)` = `f2c::fstring<N>` | `38` |
| `CppArrayType` | `arr_type_name(elem, rank, omit_rank=(rank==1))` | `39-42` |
| `CppPointerType`（函数） | `t.signature` | `43-45` |
| `CppPointerType`（数据） | `<pointee>*` | `46` |
| `CppReferenceType` | `<pointee>&` | `47-48` |
| `CppTemplateType` / `CppNamedType` | `t.name` | `49-52` |
| 未知 | 抛 `PipelineError` | `53-55` |

`emit_type = type_to_string` 向后兼容别名（`types.py:59`）。

---

## 8. `runtime/abi_mangle.h` ↔ Python 侧对照

`abi_mangle.h` 是 C++ 侧**链接器符号**的唯一权威。与 Python 侧对照：

| 语义 | Python 侧 | C++ 侧 | 一致性 |
|---|---|---|---|
| 非 module 过程符号 | `mangle()` → `name_` | `F2C_ABI_PROC(name)` → `name ## _` | ✅ 两编译器一致（`abi_mangle.h:19,27`） |
| module 过程符号 | `module_symbol(m,n)` → 宏 | gfortran `__m_MOD_n`；ifort `m_mp_n_`（`abi_mangle.h:20,28`） | ✅ 同一宏 |
| PROGRAM 入口 | `program_entry_symbol()` → `"MAIN__"` | 由 emitter 直接字面量（非本头文件） | ✅ `target.py:424-433` |
| BIND(C) | `declared_symbol(is_bind_c=True)` → 裸名 | 不参与宏（裸 C 名） | ✅ |
| 延迟 CHARACTER module 变量 | `char_len_module_symbol(m,n)` → `F2C_ABI_CHAR_LEN_SYM(m,n)` | gfortran：`F2C_ABI_MODULE(m,n) __asm__("_F." #m "_MOD_" #n)`；else 退化为普通 module 符号（`abi_mangle.h:48-53`） | ✅ |
| LOGICAL `.TRUE.` | `logical_literal_name(w, val)` → `F2C_TRUE4` 等；`names.py:132-142` | `F2C_LOGICAL_TRUE_4/8`：gfortran `1/1LL`，ifort `-1/-1LL`（`abi_mangle.h:77-83`） | ✅（名字不同：`names.py` 产出的是**全局常量名**，其值由运行时按 `F2C_LOGICAL_TRUE_*` 定义；两者关系待确认到定义处） |

**是否一致**：
- 非 module 过程：一致。
- module 过程：**Python 的 `mangle()` 不等于 ifort module 修饰**——但生产路径对 module 过程走 `module_symbol()` 宏，故一致；`mangle()` 只用于非 module 语义处（EXTERNAL 实参、COMMON 名等，§2.8 已列）。
- 头文件默认（无宏）取 gfortran（`abi_mangle.h:31-35, 73-76`）；每个生成单元由 `compiler_header_macros` 显式定义一个（`mangle.py:80-84`）。

---

## 9. ABI 与类型宽度（`int_width` / `real_width`）

**核心事实**：宽度**不在** `AbiTarget` 上；它随**文件**走。

1. `AbiTarget` 无宽度字段（§2.2）。
2. 宽度来自 `file_flags.int_width` / `real_width`（`infrastructure.py`），经 `TypeMappingFlags` 传入（`type_decl_pass.py:82-85`）。
3. ABI 层的宽度消费点：
   - `wrap_call_arg(int_width=..., real_width=...)`（`call_hir.py:358`；`wrap_call_arg` 签名 `call_lowering.py:66-67`）→ 存入 `CppF2CArg(int_width, real_width)`（`call_lowering.py:126,134,204,225,345`）。
   - `CppF2CArg.render` 用它们把**纯字面量**加宽到文件的有效类型（§4.5）：整数字面量 → `f2c_i<W>`，裸 LOGICAL → `F2C_TRUE<W>`，FLOAT → `f2c_r<W>`，关系表达式 → `f2c_l<W>`（`expressions.py:180-232`）。**变量/函数操作数不加宽**（本就 `f2c_*` 类型）。
4. `mangle.compiler_header_macros(compiler, int_width, real_width)`：**宽度参数被 `del` 掉、不发任何宏**（`mangle.py:70`）。原因（`mangle.py:61-69`）：生成器把每个裸类型解析成显式名（`f2c_i4/f2c_i8`…），生成代码**不询问**运行时的宽度配置。测试钉死：任何配置下都不出现 `F2C_INTEGER_IS_I8` / `F2C_REAL_IS_DOUBLE`（`tests/unit/test_abi.py` 的 `test_no_default_width_macros_are_emitted`）。
5. 逻辑真值也按宽度区分：`logical_literal_name(width, ...)`（`names.py:132-142`）——4 字节与 8 字节 LOGICAL 是不同 ABI 类型。

**宽度相关的一致性风险（代码事实）**：`CppF2CArg` 只对**纯字面量**加宽；若一个 8 字节默认 INTEGER 的字面量以 4 字节传给 8 字节哑元，加宽以文件宽度为准（`expressions.py:187-189`），故调用方与被调方必须**同为 i8**（同一编译配置）。跨配置混链不在本层处理范围。

---

## 10. 待确认清单（无法从代码确定）

1. `mangle()` / `safe_ident()` 的**空格删除**权威位置（§2.3）——两者都不删空格；假设在 lexer/parser，未在本层代码证实。
2. `AbiTarget.safe_ident` 的 memoization（`target.py:500-503` 注释云 memoized）——本体无 `@lru_cache`（§2.6）。
3. `symbol_collector` 给 **module 过程**设置 `cpp_name = emit_abi_func_name(uname)`（字面量 `name_`）是否与 ifort module 修饰（`mod_mp_name_`）冲突（§2.8）——渲染侧走宏，`cpp_name` 的实际消费点未逐一核实。
4. OPTIONAL 标量「就地解引用」的具体位置（`calling.py:163-164` 注释）——`_emit_scalar_derefs` 明确跳过，`\`就地\`的具体消费点未追。
5. `needs_hidden_char_len` 的编译探针（gfortran `-fdump-tree-original`）与 CLIB 表的编译探针（`target.py:48-51`）本身——注释云已验证，本文未复跑。
6. `f2c_true4`/`f2c_false4` 小写全局常量与 `F2C_LOGICAL_TRUE_4` 宏的确切定义关系（§8 最后一行）。
7. BIND(C) **定义**侧若含 CHARACTER 哑元：`build_unit_params` 无条件调用 `needs_hidden_char_len`（`unit_hir.py:70`），会对该哑元追加隐藏长度槽——这是否与 C ABI 冲突，未取语料验证（parser 侧对 CHARACTER BIND(C) 声明返回 `None`，`parser.py:1966-1968`，但定义侧可能由别处产生）。
8. `char_star_null` 的 `_f2c_cat_<tc>` 临时量在 `nullptr` 之外的初始化语义（`call_lowering.py:493-508`）——文件未展开。

---

## 11. ABI 层依赖关系速查

```
src/abi/target.py     (无 import 依赖；self-contained 常量表)
   ↑
src/abi/mangle.py     → target.DEFAULT_TARGET
src/abi/names.py      (无 type_mapping/cpp_ir import；standalone 名称权威)
src/abi/arg_classes.py(standalone，仅字符串)
   ↑
src/abi/types.py      → cpp_ir.cpp_types（惰性 → type_mapping）
src/abi/calling.py    → mangle.DEFAULT_TARGET, cpp_ir.nodes(CppParam), cpp_ir.cpp_types,
                        type_mapping（惰性）, abi.names（惰性）
   ↑
src/abi/call_lowering.py → abi.arg_classes, cpp_ir.*, type_mapping（惰性）, cpp_ir.emitter（惰性）
```

消费方向：`passes/`、`lowering/`、`cpp_ir/` → `src/abi/`（单向，`arg_classes.py:29-31` 声明由 `tests/unit/test_layer_imports.py` 强制）。
