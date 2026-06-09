# DeepF2C — 技术架构

## 1. 工具链架构

```
┌──────────────────────────────────────────────────────────────┐
│                    DeepF2C Converter                          │
├──────────────────────────────────────────────────────────────┤
│  输入层                                                       │
│  ┌──────────┐  ┌──────────┐  ┌──────────────────────┐       │
│  │ .f/.for   │  │  .f90    │  │  配置文件 (.json)    │       │
│  │ (F77)     │  │ (F90)    │  │  转换规则/选项       │       │
│  └────┬─────┘  └────┬─────┘  └──────────┬───────────┘       │
│       └──────────────┴─────────────────────┘                 │
│                         ↓                                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ 预处理层: INCLUDE展开、注释处理、编码检测             │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         ↓                                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ 词法+语法分析: Tokenizer → Parser → AST              │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         ↓                                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ 语义分析: 符号表、类型推导、COMMON合并、调用图        │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         ↓                                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ AST转换: Fortran AST → C++ AST、ABI适配              │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         ↓                                    │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ 代码生成: AST JSON → .cpp/.h + runtime 拷贝           │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         ↓                                    │
│  输出层: .cpp / .h / runtime/ / 转换报告                  │
└──────────────────────────────────────────────────────────────┘
```

## 2. 分层设计

| 层级 | 模块 | 职责 |
|------|------|------|
| **预处理层** | `steps/step2_preproc.py` | INCLUDE 展开、注释处理、编码转换 |
| **词法分析层** | `lexer/lexer.py` | Fortran 源码 Tokenization（双模式：F77固定+F90自由） |
| **语法分析层** | `parser/parser.py` | Recursive-descent Fortran AST 构建 |
| **语义分析层** | `semantic/analyzer.py` | 符号表、类型推导、COMMON 合并、调用图 |
| **AST 转换层** | `steps/step5_transform.py`, `transformer/` | 当前 S5 为 pass-through；`transformer/` 为后续 C++ AST 抽象预留 |
| **ABI 适配层** | `codegen/generator.py`, `abi/` | 当前命名宏和 `void*` 接口主要在生成器中实现；`abi/` 为后续平台化适配预留 |
| **代码生成层** | `codegen/generator.py` | C++ 源码、头文件、可选 COMMON 共享文件 |
| **调度器** | `pipeline.py` | 串联 7 个步骤，增量处理 |
| **测试框架** | `run.py` | 5 Phase Python/CMake 混合，黑名单和 skip 传播 |

## 3. 管线步骤

```
S1: DISCOVER  →  S2: PREPROCESS  →  S3: PARSE  →  S4: ANALYZE
     ↓                                                  ↓
S5: TRANSFORM  →  S6: GENERATE  →  S7: PACKAGE  →  .cpp/.h
```

每个步骤是独立的 `.py` 文件，可单独执行。步骤如下：

| 步骤 | 脚本 | 输入 → 输出 |
|------|------|------------|
| S1 | `step1_discover.py` | 用户路径 → `manifest.json` |
| S2 | `step2_preproc.py` | `manifest.json` + 源文件 → `preproc.json` |
| S3 | `step3_parse.py` | `preproc.json` → `parse.json` (AST) |
| S4 | `step4_analyze.py` | `parse.json` → `analyze.json` (符号表) |
| S5 | `step5_transform.py` | `parse.json` + `analyze.json` → `transform.json`（当前为 pass-through 文件清单） |
| S6 | `step6_generate.py` | `parse.json` + `analyze.json` → `.cpp` + `.h` + runtime 拷贝 |
| S7 | `step7_package.py` | 生成文件 → `f2c_output/` + 报告 |

### 步进控制

```bash
python pipeline.py src/ --to-step parse       # 只解析不生成
python pipeline.py --from-step analyze         # 从语义分析继续
python pipeline.py --from-step parse --to-step transform  # 指定范围
python pipeline.py --status                    # 查看进度
python steps/step3_parse.py --work-dir .f2c_work/ --force  # 单独重跑
```

## 4. AST 节点定义

`ast_nodes.py` 定义了当前使用的 AST 节点、符号表结构和类型映射，分为：

- **程序单元**: Program, Subroutine, Function, BlockData, Module
- **语句**: Declaration, Assignment, Call, IfBlock, DoLoop, Goto, ComputedGoto, ArithmeticIf, Return, Stop, IoStatement, Format, DataStmt, SelectCase, WhereConstruct, ForallConstruct, ImpliedDo
- **表达式**: BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, SubstringRef, FunctionCall
- **分析结构**: SymbolInfo, CommonBlockInfo

每个节点通过 `@dataclass` 定义，自动获得 `__init__`、`__repr__` 等方法。

## 5. 类型映射表

`FORTRAN_TO_C_TYPE` 和 `FORTRAN_TO_C_SIZE` 字典提供了完整的类型映射：

```python
FORTRAN_TO_C_TYPE = {
    "INTEGER": "int32_t", "INTEGER*8": "int64_t",
    "REAL": "float", "DOUBLE PRECISION": "double",
   "COMPLEX": "f2c_complex", "COMPLEX*16": "f2c_dcomplex",
    "LOGICAL": "int32_t",
}
```

## 6. 代码生成器

`codegen/generator.py` 负责：

1. **文件头部**：包含头文件、extern "C" 块、前向声明
2. **隐式声明**：按函数作用域根据 `IMPLICIT` 规则自动补全未声明变量（不再使用文件级全局变量）
3. **PROGRAM → main()**：将 Fortran PROGRAM 体包裹在 C++ main() 中
4. **SUBROUTINE → void func()**：指针参数映射
5. **FUNCTION → T func()**：返回值映射
6. **I/O → 逗号运算符链式调用**：`write(6,*) a, b, c` → `f2c::write(6), a, b, c;`；FORMAT 解析、隐含 DO→`f2c::ido(...)`、`(a)`+char→`%c`；连续字符项自动去除前导空格
7. **DATA → 一次性初始化/逐元素赋值**：声明期可合并为 `static f2c::data_var<T>`，数组多值可回退为逐元素赋值
8. **字符类型**：`CHARACTER*1`→`char`，`CHARACTER*N`→`f2c_string<N>`
9. **子串 & 内部 WRITE**：`buf(i,j)(2:3)`→`SubstringRef` 展开；内部 WRITE→sprintf+逐字符拷贝
10. **多维数组**：声明为 `a[2][3]` 保持维度分离，非扁平化 `a[6]`
11. **标签 & ERR=**：`10 write(...)` 生成 `label_10:`；`err=20` 生成错误分支 goto
12. **`(a)` 格式**：单字符用 `%c`，字符串用 `%s`，区分处理避免段错误
13. **共享文件生成**：存在 COMMON 块时生成 `common_blocks.h/cpp`；当前不直接生成 `abi_config.h`、`column_major.h` 或 `CMakeLists.txt`

## 7. C++ 运行时辅助库

### 7.1 设计动机

Fortran 的多项语义无法简单地映射到单行 C 代码，因此采用运行时辅助库方案：

- **I/O 语义**：FORMAT 格式字符串、文件号管理、ERR/END 分支、隐含 DO 循环
- **字符串语义**：定长空格填充、INDEX/LNBLNK/ICHAR 等内建函数
- **数组语义**：列主序、切片、ALLOCATABLE、整体运算
- **COMMON 块**：跨文件共享内存、BLOCK DATA 初始化

- 转换后的 C++ 代码只包含一层薄调用，复杂逻辑在辅助函数中
- 辅助库以头文件（`.h`）形式提供，编译时内联，零额外链接开销
- C++ 编译时通过 `-I <项目>/deepf2c` 包含路径直接引用，**不在每次转换时拷贝**

### 7.2 运行时库组件

```
deepf2c/runtime/
├── common.h              # 统一入口，包含所有标准头和辅助声明
├── intrinsics.h          # 标量内建函数库（SIGN/DIM/NINT/ABS/MAX/MIN/三角函数...）
├── array.h               # 数组描述符 1D/2D/3D（切片、ALLOCATE、形状查询）
├── array_intrinsics.h    # 数组内建函数（SUM/MATMUL/TRANSPOSE/PACK/CSHIFT/RESHAPE...）
├── unit_manager.h        # 全局单例文件号管理器
├── write.h               # WRITE 辅助（格式化/默认输出）
├── io.h                  # OPEN/CLOSE/READ/INQUIRE 链式 builder
├── common_manager.h      # COMMON 块注册管理器（跨文件共享内存）
├── f2c_data.h            # DATA 初始化包装器
├── f2c_implied_do.h      # 隐含 DO 表达式包装器
├── fortran_string.h      # Fortran 字符串类型（定长、空格填充）
└── stop.h                # STOP/PAUSE/ERROR STOP 处理
```

### 7.3 各组件职责

| 文件 | 提供的内容 |
|------|-----------|
| `common.h` | f2c_integer/f2c_real/f2c_double/f2c_logical/f2c_complex 等 typedef，F2C_IDX2/F2C_IDX3 列主序宏。统一入口。 |
| `intrinsics.h` | 60+ 标量内建函数：SIGN/DIM/MOD/MODULO/NINT/AINT/ANINT/ABS/MAX/MIN (含 F77 变体)、DBLE/CMPLX/DCMPLX/CONJG/AIMAG、EXP/LOG/SQRT、三角函数、FLOAT/IFIX/IDINT/SNGL |
| `array.h` | `f2c_arr1d<T>` / `f2c_arr2d<T>` / `f2c_arr3d<T>` 数组描述符模板。支持 1基索引 `at(i,j)`、切片 `slice(i1,i2,step)` / `slice_row` / `slice_col`、ALLOCATE/DEALLOCATE、形状查询、**运算符重载**（`+` `-` `*` `/` 逐元素、`> < >= <= == !=` 逻辑掩码、`+=` `-=` `*=` `/=` 复合赋值、标量广播） |
| `array_intrinsics.h` | 17 个数组内建函数：SUM/PRODUCT/MAXVAL/MINVAL/MAXLOC/MINLOC/DOT_PRODUCT/MATMUL/TRANSPOSE/ANY/ALL/COUNT/CSHIFT/EOSHIFT/PACK/UNPACK/RESHAPE |
| `unit_manager.h` | `f2c::UnitManager` 单例，管理 unit→FILE* 映射，init_defaults()/open_unit()/close_unit()/rewind_unit()/backspace_unit()/endfile_unit()/get_fp() |
| `write.h` | `fortran_format_to_printf`、`f2c::write(...)`、`write_builder`、列表定向输出和 FORMAT 输出 |
| `io.h` | `f2c::open/close/rewind/backspace/endfile/read/inquire` builder API，析构时执行 OPEN/CLOSE/定位/READ/INQUIRE 操作 |
| `common_manager.h` | `f2c::CommonRegistry` 单例，declare<T>()/link()/get<T>()/register_blockdata()/init_all_blockdata()，COMON 块 BLOCK DATA 初始化 |
| `f2c_data.h` | `f2c::data_var<T>`、`f2c::data_arr<T,N>`，模拟 DATA 一次性初始化和跨调用保留 |
| `f2c_implied_do.h` | `f2c::ido(start,end[,step], lambda)`，支持嵌套隐含 DO 的延迟展开 |
| `fortran_string.h` | `f2c::f2c_string<N>` 模板类，substr/trim/len_trim/operator+，ADJUSTL/INDEX/SCAN/ICHAR/CHAR/LGE/LNBLNK 等全部字符串内建函数。**含 `const char*` 和 `char` 重载**以兼容代码生成器产出的 `char[N]` 和 `char` 类型 |
| `stop.h` | f2c::fortran_stop / fortran_error_stop / fortran_pause |

### 7.4 架构集成

```
S6: GENERATE
     ↓
  ┌─ .cpp 文件生成 (codegen/generator.py)
  │    ↓
     │  #include "runtime/common.h"   ← 生成的代码中包含（级联包含所有运行时）
     │  f2c::write(6), a, b, c;        ← 逗号运算符链式 I/O（类似 Fortran 的 write(6,*) a, b, c）
     │  f2c::write(6, "(I5,F10.3)"), i, x;
     │  f2c::read(5), i;
     │  f2c::open(10).file("x.dat");
  │  f2c::units().get_fp(6)
  │  f2c::common_registry::get<T>("foobar")
  │  f2c::f2c_string<10> c;
  │  f2c::fortran_stop("error");
  │
  │  // 数组整体运算 — 运算符重载，可读性高
  │  f2c_arr1d<f2c_real> c = a + b;           // 逐元素加
  │  f2c_arr1d<f2c_logical> mask = a > 2.5f;  // 比较掩码
  │  a += b;                                    // 原地复合赋值
  │
     └─ 运行时文件引用 (S6 复制到输出目录)
       ↓
     f2c_output/runtime/
     ├── common.h
     ├── intrinsics.h
     ├── array.h
     ├── array_intrinsics.h
     ├── unit_manager.h
     ├── write.h
     ├── io.h
     ├── common_manager.h
     ├── f2c_data.h
     ├── f2c_implied_do.h
     ├── fortran_string.h
     └── stop.h
```
> 当前实现会在 S6 生成阶段复制 `deepf2c/runtime/` 到输出目录的 `runtime/`，生成的 `.cpp` 通过 `#include "runtime/common.h"` 引用。
| 代码生成 | 字符串模板 | 灵活、可调试 |
| 中间格式 | JSON | 可读、可持久化、步骤间解耦 |
| 测试 | gfortran + g++ 输出逐行对比 | 严格字符串级别验证 |
| CLI | argparse | Python 标准库，零依赖 |
| I/O 转换 | C++ 运行时头文件库 | 封装 FORMAT 解析/文件管理/列表定向格式 |
| 跨平台符号 | 头文件大写声明 + 平台 `#define` | 条件编译：Linux→`#define UPPER lower_`，Windows→`#define UPPER UPPER` |
| 数组 | `f2c_arrNd<T>` 模板描述符 | 列优先、1基索引、切片视图、运算符重载 |
| 字符 | `f2c_string<N>` 模板类 | 定长空格填充、Fortran 字符串语义 |

## 9. 测试框架

`run.py` — 基于 CMake 的三阶段测试框架：

| 阶段 | 操作 |
|------|------|
| Phase 1 | `run_pipeline()` 将每个 `.f` 文件转换为 C++ |
| Phase 2 | `generate_cmake()` + `build_cmake()` 分别编译 Fortran 和 C++ 版本 |
| Phase 3 | 运行两个可执行文件，用 `compare()` 做空行过滤、数值 token 规范化后的输出比较 |

**CLI 标志**：
| 标志 | 用途 |
|------|------|
| `-v` / `--verbose` | 失败时显示并排对比 |
| `-j N` | 并行编译任务数 |
| `--filter PAT` | 按名称模式筛选测试 |
| `--int8` / `--real8` | 传递至管线以匹配 Fortran 编译标志 |
| `--gfortran` | 使用 `_` 后缀（兼容 gfortran） |
| `--clean` | 构建前清理 |
| `--keep` | 测试后保留构建工件 |

**通过的判定标准**：Fortran 和 C++ 输出的每一行，经 `rstrip()` 去除行尾空格后，必须逐字符完全相同。

## 10. 近期改进 (2026-06-10)

### 解析器
- **运算符优先级爬升**：从平铺式递归改为 Pratt parser，正确处理 `**` > `* /` > `+ -` > `//` > 比较 > 逻辑的优先级层次

### 代码生成器
- **嵌套 implied-DO 值捕获**：外层循环变量通过 `[&, j]` 显式值捕获传入内层 lambda，消除悬垂引用
- **DIMENSION 隐式类型推断**：无显式类型的 DIMENSION 声明按首字母 I-N → INTEGER 规则
- **Fortran 格式反转义**：`_fmt_str()` 将 `''` → `'` 后再传入运行时
- **`f2c::sprintf` 内部 WRITE**：新构建器替代冗长的 temp buffer + snprintf + pop_back + 拷贝流程

### Runtime
- **`write_builder`**：析构函数输出 trailing 文字（如 `)`），f2c_string 用 `fwrite` 输出全宽字符
- **`read_builder`**：f2c_string 用 `fread` 读取精确 N 字符（含空格）
- **`fortran_format_to_scanf`**：格式符根据 `F2C_INTEGER_IS_I8`/`F2C_REAL_IS_DOUBLE` 宏适配
- **`F2C_FMT_INTEGER`**：Linux LP64 用 `%21ld`，Windows LLP64 用 `%21lld`
