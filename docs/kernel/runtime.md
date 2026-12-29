# C++ 运行时库 (`src/alforce/runtime/`) 开发设计文档

本文档逐层描述 alforce 生成的 C++ 代码所依赖的 **header-only C++17 运行时**。目标读者是
完全不熟悉本项目的 agent：只要读完本文，就应能理解每个头文件的职责、每个公共 API 的
签名与语义、以及生成代码与运行时之间的契约。

> **架构已更新（`refactor/v0.2.0-swarm`）**：最新运行时已完成四项结构收口并由静态门禁 `scripts_v2/util/check_runtime_abi_hygiene.py`（W1，`ENFORCE_IO_STATE_METHODS = True`）机械守护：
> 1. **`UnitInfo` 5 方法正交 I/O 状态机**（`runtime/unit_manager.h:L440-585`）；
> 2. **`detail/fortran_io_bridge.h` 混编 I/O 隔离桥**（18 条 `static_assert` 锁定 `GFORTRAN_8` 布局 + `ifort && F2C_MIXED_BUILD` 强符号）；
> 3. **`char_scalar_traits<T>` 单一标量字符串协议**（`array_traits.h:L174` + `fortran_string.h:L163-360`）；
> 4. **`array_traits<A>` + `fortran_common_type_t<A,B>`** 非侵入数组协议与 F2018 Table 10.2 精确数值提升（`array_traits.h:L1-324`）。

## 0. C++17 Header-Only Runtime 总览与四大架构支柱

```mermaid
flowchart TB
    GEN["生成的 C++17 翻译单元 (.cpp/.h)\n#include runtime/common.h + runtime/abi_mangle.h\n显式定宽标量 f2c_i*/r*/l*/c* + 会话级 F2C_MIXED_BUILD"]

    subgraph P1["支柱 1: ABI 与闭包边界 (abi_mangle.h + common.h)"]
        MANGLE["F2C_ABI_PROC / F2C_ABI_MODULE / F2C_ABI_CHAR_LEN_SYM\nF2C_ABI_ALLOC_CHAR_{RES,DUMMY}_*\nF2C_LOGICAL_TRUE_{4,8} (gfortran=1 / ifort=-1)\nCONTAINS 闭包跳板: proc_stubs + proc_pool[256] + proc_scope"]
    end

    subgraph P2["支柱 2: UnitInfo 5 方法正交 I/O 状态机 (unit_manager.h)"]
        UNIT["1. can_use_formatted_fast_append()\n2. invalidate_position_cache() (保 nonadv_pending/record_open)\n3. flush_pending_output() (落盘 UnfBuf/stdio 后清缓存)\n4. finalize_open_record() (Tn 尾填充 + 换行)\n5. reset_on_reposition() / reset_connection_state()\n+ thread_local internal_io_frame (DTIO -10/-6)"]
    end

    subgraph P3["支柱 3: 零开销字符与数组协议 (array_traits.h)"]
        CHAR["char_scalar_traits 单一标量协议 (fortran_string.h)\nfstring / fstring_view / fstring_dyn / substr_proxy\nfortran_char / _fstr_concat (排除 fstrs_view)\n统一 _slen/_sptr 与空格补齐 fortran_str_compare"]
        ARR["array_traits + fortran_common_type_t\n非侵入特化 (无 CRTP 基类, 保 standard-layout)\narr / farrs / fstrs_view / 惰性 _ew_*\nbyte-exact POD fortran_array (40B gfortran / 48B ifx)\n严格 F2018 Table 10.2 数值提升 (防 int8+int16->int)"]
    end

    subgraph BRIDGE["混编隔离桥 + W1 静态门禁"]
        IOB["detail/fortran_io_bridge.h\n唯一授权 Fortran 运行时 ABI 桥接文件\nGFORTRAN_8 参数块 (18 条 static_assert) + 弱 _gfortran_st_*\nifort+F2C_MIXED_BUILD 强符号 for_inquire/flushqq_/fseek"]
        W1["scripts_v2/util/check_runtime_abi_hygiene.py (W1 门禁)\n1. 禁止桥外出现私有编译器 ABI 布局与魔数\n2. ENFORCE_IO_STATE_METHODS=True 禁止桥外直接改写 5 个 I/O 状态字段"]
    end

    NATIVE["原生 Fortran 运行时与混编对象\nlibgfortran.so / 静态 libifcore.a"]

    GEN --> P1
    GEN --> P2
    GEN --> P3
    UNIT <-->|"双连接位置同步"| IOB
    IOB <-->|"弱/强 C ABI 符号"| NATIVE
    W1 -.->|"静态守护"| UNIT
    W1 -.->|"静态守护"| IOB
```

### `UnitInfo` 5 方法正交状态迁移（`unit_manager.h:L440-585`）

```mermaid
stateDiagram-v2
    [*] --> Closed: "初始态"
    Closed --> OpenCached: "OPEN / 首次顺序格式化追加\ncan_use_formatted_fast_append() == true"
    Closed --> OpenUncached: "OPEN (混编/无格式/DIRECT/READ)"
    OpenCached --> OpenCached: "纯追加 WRITE\nadvance_formatted_append()"
    OpenCached --> OpenUncached: "INQUIRE / 读切换 / 非追加\ninvalidate_position_cache()\n(保留 nonadv_pending 与 record_open)"
    OpenCached --> OpenRecordOpen: "ADVANCE='NO' WRITE\nrecord_nonadv_cursor_pos()"
    OpenUncached --> OpenRecordOpen: "ADVANCE='NO' WRITE"
    OpenRecordOpen --> OpenUncached: "推进 WRITE / 关闭前\nfinalize_open_record() (Tn pad + 换行)"
    OpenUncached --> OpenUncached: "同步点 (UnfBuf / stdio)\nflush_pending_output()"
    OpenCached --> Repositioned: "REWIND / BACKSPACE / ENDFILE\nreset_on_reposition()"
    OpenUncached --> Repositioned: "reset_on_reposition()"
    OpenRecordOpen --> Repositioned: "finalize_open_record() -> reset_on_reposition()"
    Repositioned --> OpenUncached: "后续 I/O"
    OpenUncached --> Closed: "CLOSE -> reset_connection_state()"
    OpenCached --> Closed: "CLOSE -> reset_connection_state()"
```

> **方法论声明**：本文所有结论均来自**代码本身**（类/函数签名、模板参数、宏、`static_assert`、
> 常量）。docstring / 注释可能已经过时，因此仅用于**定位**，不作为事实依据。
> 凡只能由注释支撑、代码未证实的结论，均显式标注「注释云云，代码未证实」。
> 每条论断附 `相对路径:行号`（相对仓库根 `<repo>`）。

---

## 1. 命名空间与总体组织

### 1.1 命名空间约定

运行时的**全部**符号都位于 `namespace f2c`（例外见下）。`common.h:564` 打开
`namespace f2c`，`common.h:1073` 关闭，随后 `common.h:1075` 之后的 `f2c_arg` 等自由函数
在**全局命名空间**（不在 `f2c` 内）——这是有意为之：它们由宏/生成代码直接调用。

| 命名空间 | 所在头文件:行 | 内容 |
|---|---|---|
| `f2c` | 各头文件主命名空间 | 所有类型、内建、I/O |
| `f2c::sec` | `array_v2.h:75-79` | 段标记 `all` / `upto` / `from`（避开与 `f2c::all` 归约重名） |
| `f2c::detail` | `common.h:1021-1071`、`write.h:2124-2144`、`write.h:2182-2204`、`io.h:563-637` | sink 类型、格式缓存 |
| `f2c::read_fmt_detail` | `io.h:563` | 读格式缓存 |
| `extern "C"` | `io.h`/`unit_manager.h`/`write.h` 内 | 与 libgfortran 的弱符号桥 |

规则见 `AGENTS.md`：`namespace f2c { void cexp(...); }` —— `f2c` 内**不**再加
`f2c_` / `fortran_` 前缀。少数历史名字（`f2c_strcpy`、`f2c_arg`、`f2c_write_depth`）
带前缀，它们要么在全局命名空间，要么是有意保留。

### 1.2 include 依赖图

唯一的聚合入口是 `common.h`。生成代码只需 `#include "runtime/common.h"`。其内部
include 顺序（**顺序本身是契约**，见各条注释）为：

```
common.h
├─ runtime/abi_mangle.h        (common.h:24)   ABI 宏常量，LOGICAL 真值需要
├─ f2c_implied_do.h            (common.h:543)
├─ f2c_data.h                  (common.h:546)
├─ f2c_ptr_array.h             (common.h:549)
├─ f2c_scalar_ptr.h            (common.h:550)
├─ intrinsics.h                (common.h:551)
├─ fortran_descriptor.h        (common.h:554)  → 内含 array_v2.h
├─ array.h                     (common.h:1189) → 内含 array_v2.h
├─ array_dispatch.h            (common.h:1192)  需要 arr/farrs/farrs_view/fortran_array 已在作用域
├─ array_intrinsics.h          (common.h:1193) → array.h + array_intrinsics_v2.h
├─ unit_manager.h              (common.h:1194)
├─ fortran_string.h            (common.h:1195)  必须在 write.h 之前：write_list 需要 fstring<N>
├─ write.h                     (common.h:1196) → f2c_data.h, unit_manager.h
├─ io.h                        (common.h:1197) → unit_manager.h, stop.h
├─ common_manager.h            (common.h:1198)
├─ namelist.h                  (common.h:1199) → unit_manager.h
└─ stop.h                      (common.h:1200)
```

`array_intrinsics.h` 只有 4 行，是桥接头（`array_intrinsics.h:3-4`）：
`#include "array.h"` + `#include "array_intrinsics_v2.h"`。

### 1.3 每个头文件一句话职责

| 头文件 | 行数 | 一句话职责 |
|---|---|---|
| `abi_mangle.h` | 84 | 用宏生成与目标 Fortran 编译器一致的链接符号名 + ABI 真值常量 |
| `common.h` | 1379 | 聚合入口：类型别名、LOGICAL 语义、复数、位内建、`common_ref`、`f2c_arg`、COMMON 绑定宏、格式宏 |
| `f2c_data.h` | 105 | DATA 语句初始化包装 `data_var<T>` / `data_arr<T,N>` |
| `f2c_implied_do.h` | 179 | Fortran 隐含 DO 生成器 `implied_do` / `implied_do_ref` |
| `f2c_ptr_array.h` | 212 | F90 POINTER 数组 `ptr_array<T>` |
| `f2c_scalar_ptr.h` | 44 | F90 POINTER 标量 `scalar_ptr<T>` |
| `intrinsics.h` | 1155 | 标量内建（SIGN/MOD/SIGN/NINT/…）与数学/随机/时间函数 |
| `array_v2.h` | 4112 | 统一数组类型 `arr<T,N>`、静态形状 `farrs` / `farrs_view`、段/切片、逐元素算子 |
| `array.h` | 23 | 薄转发：前向声明 `data_var<T>` 并 include `array_v2.h` |
| `array_dispatch.h` | 121 | `f2c::array<T,N,...>` 别名模板，按 `abi`/`own`/`ext<>` 分派到四种实现 |
| `array_intrinsics.h` | 4 | 桥接 `array.h` + `array_intrinsics_v2.h` |
| `array_intrinsics_v2.h` | 918 | 数组内建：SUM/MATMUL/TRANSPOSE/CSHIFT/RESHAPE/PACK/… |
| `fortran_descriptor.h` | 1381 | 本机 Fortran 描述符镜像 `fortran_array<T,Rank>` 与 `slice_view` |
| `fortran_string.h` | 2676 | CHARACTER 家族：`fstring<N>`/`fstring_view`/`fstring_dyn`/`fortran_char`/`fstrs_view` + 字符串内建 |
| `unit_manager.h` | 2619 | Fortran 单元号→FILE* 注册表 `UnitManager` + libgfortran 弱符号桥 |
| `write.h` | 5417 | 格式化/表控输出：Fortran FORMAT→printf、`write_builder`、`sprintf_builder` |
| `io.h` | 3520 | 输入与其它 I/O 语句：`open`/`close`/`rewind`/`backspace`/`endfile`/`read`/`inquire` |
| `common_manager.h` | 258 | COMMON block 注册表 `CommonRegistry` + 字节偏移包装 `common_block` |
| `namelist.h` | 403 | NAMELIST 读写构建器 |
| `stop.h` | 137 | `STOP`/`ERROR STOP`/`PAUSE`/运行时错误终止 |

---

## 2. `common.h` —— 聚合入口与核心类型

### 2.1 平台/配置宏

| 宏 | 位置 | 语义（代码可证） |
|---|---|---|
| `F2C_API` | `common.h:27-35` | Windows 下 `__declspec(dllexport/dllimport)`（由 `F2C_EXPORTS` 选择）；其它平台 `__attribute__((visibility("default")))` |
| `F2C_LOGICAL_TRUE_4` | `abi_mangle.h:77-83` | `.TRUE.` 的存储模式：ifort 为 `-1`，否则为 `1` |
| `F2C_LOGICAL_TRUE_8` | `abi_mangle.h:78-83` | 同上，8 字节宽度（`-1LL` / `1LL`） |
| `F2C_IDX2(i,j,d1)` | `common.h:557` | 列主序 2D 平面偏移：`((j)-1)*(d1)+((i)-1)` |
| `F2C_IDX3(i,j,k,d1,d2)` | `common.h:558` | 列主序 3D 平面偏移 |
| `F2C_FMT_I4` | `common.h:1175-1177` | 表控输出 INTEGER*4 字段 `" %12d"`（可 `-D` 覆盖） |
| `F2C_FMT_I8` | `common.h:1178-1180` | `" %20lld"` |
| `F2C_FMT_REAL` | `common.h:1181-1183` | `" %#.9g"` |
| `F2C_FMT_DOUBLE` | `common.h:1184-1186` | `" %#.17g"` |
| `F2C_COMMON(block)` | `common.h:1166` | 展开为 `(f2c::common_binder(::block##_))`，**强制 `::` 限定**块基符号 |

`common.h:1157` 那条注释云云（"`F2C_COMMON` 宏返回括号包裹的临时对象"）与
`common.h:1166` 的实际定义一致，可证。

### 2.2 全局类型别名（宽度固定，不随 `-i8`/`-r8` 改名）

关键设计（`common.h:45-56` 注释云云，代码可证）：**每种宽度一个名字**，生成器按源文件的
有效 flag 显式挑选宽度，因此同一份生成代码在任何配置下都编得过，运行时**不再**需要
`F2C_INTEGER_IS_I8` 之类的重定向宏。

| 别名 | 位置 | 底层类型 | Fortran 对应 |
|---|---|---|---|
| `f2c_i1` | `common.h:58` | `int8_t` | INTEGER*1 / BYTE |
| `f2c_i2` | `common.h:59` | `int16_t` | INTEGER*2 |
| `f2c_i4` | `common.h:60` | `int32_t` | INTEGER*4 / 默认 INTEGER (`-i4`) |
| `f2c_i8` | `common.h:61` | `int64_t` | INTEGER*8 / INTEGER (`-i8`) |
| `f2c_i16` | `common.h:62` | `__int128` | INTEGER*16（GNU 扩展，仅 gfortran） |
| `f2c_r4` | `common.h:64` | `float` | REAL*4 / 默认 REAL (`-r4`) |
| `f2c_r8` | `common.h:65` | `double` | REAL*8 / REAL (`-r8`) / DOUBLE PRECISION |
| `f2c_r16` | `common.h:73` | `long double` | REAL*16（**从不**受 `-r8` 影响） |
| `f2c_ptr_int` | `common.h:75` | `intptr_t` | Cray pointer / `LOC()` 的指针大小整数 |
| `f2c_l1` | `common.h:171` | `int8_t` | LOGICAL*1 |
| `f2c_l2` | `common.h:172` | `int16_t` | LOGICAL*2 |
| `f2c_l4` | `common.h:126` | **struct**（见 2.4） | LOGICAL*4 / 默认 LOGICAL |
| `f2c_l8` | `common.h:177` | **struct**（见 2.4） | LOGICAL*8 |
| `f2c_l16` | `common.h:241` | `__int128` | LOGICAL*16（GNU 扩展） |
| `f2c_c8` | `common.h:273` | **struct** | COMPLEX*8 |
| `f2c_c16` | `common.h:247` | **struct** | COMPLEX*16 |
| `f2c_c32` | `common.h:301` | **struct** | COMPLEX*32（32 字节） |

`f2c_r8` 恒为 8 字节：`common.h:66-72` 明确说明 ifort `-r8` 只提升 REAL、gfortran `-r8`
搭配 `-fdefault-double-8` 使 DOUBLE PRECISION 保持 8 字节。

logical 别名是**结构体**而非整型：`f2c_l1`/`f2c_l2` 才是裸整数（`common.h:231-236`）。
`is_f2c_logical<T>`（`common.h:237-239`）只对 `f2c_l4`/`f2c_l8` 为真——因为它们的
`std::is_integral_v` 为假，读入路径必须另走 L 描述符分支。

### 2.3 `iostat_var` —— 类型擦除的 IOSTAT sink

```cpp
struct iostat_var {                       // common.h:81-113
    void*  ptr = nullptr;
    size_t elem_size = 0;
    bool   is_bound() const;              // common.h:85
    template<typename T> void bind(T& v); // common.h:87-91
    template<typename V> void assign(V val); // common.h:100-112
};
```

`assign` 先测 8 字节、再 4/2/1 字节（`common.h:103-111`）——顺序是契约：`f2c_i4` 就是
`int32_t`，若先测 4 字节会遮蔽 `-i8` 下 8 字节的 IOSTAT 目标（`common.h:93-99` 注释云云，
代码逻辑可证）。

### 2.4 LOGICAL 类型：`f2c_l4` / `f2c_l8`

| 成员 | `f2c_l4` 行 | `f2c_l8` 行 | 语义 |
|---|---|---|---|
| 数据成员 `int32_t val` / `int64_t val` | `common.h:127` | `common.h:178` | 存储模式 |
| `f2c_l4()` | `common.h:128` | `common.h:179` | 默认 0（.FALSE.） |
| 整型模板构造 | `common.h:135-137` | `common.h:181-183` | 任意整型宽度**精确保留位** |
| `bool` 构造 | `common.h:142` | `common.h:185` | 变成目标编译器的规范真值 `F2C_LOGICAL_TRUE_*` |
| `operator int32_t()` / `operator int64_t()` | `common.h:143` | `common.h:186` | LOGICAL→INTEGER 往返 |
| `explicit operator bool()` | `common.h:144` | `common.h:187` | 真值判断 = "存储非零" |
| 整型 `operator=` | `common.h:145-147` | `common.h:188-190` | —— |
| `bool operator=` | `common.h:148` | `common.h:191` | 规范真值 |
| `operator!` | `common.h:149` | `common.h:192` | 返回规范模式 |
| `&&` `\|\|`（同型 / bool 混用） | `common.h:150-155` | `common.h:193-198` | —— |
| `==` `!=` | `common.h:156-161` | `common.h:199-213` | **比较真值**，不是原始模式 |
| `f2c_l8` × `f2c_l4` 混宽 `&&`/`\|\|` | —— | `common.h:222-225` | 结果取**更宽**类型，避免 ILP64 下二义 |

`F2C_TRUE4` / `F2C_FALSE4` 定义在 `common.h:168-169`，`F2C_TRUE8` / `F2C_FALSE8` 在
`common.h:228-229`，均为 `inline constexpr`。

### 2.5 复数类型与运算

| 类型 | 成员 | 位置 |
|---|---|---|
| `f2c_c16` | `f2c_r8 r, i;` | `common.h:247-248` |
| `f2c_c8` | `f2c_r4 r, i;` | `common.h:273-274` |
| `f2c_c32` | `f2c_r16 r, i;` | `common.h:301-302` |

`f2c_complex_div_parts(ar,ai,br,bi,qr,qi)`（`common.h:338-351`）实现 **Smith 缩放除法**，
避免中间乘积溢出（`common.h:320-337` 注释云云，算法本身可证）。所有 `operator/`
（`common.h:359-363, 371-376, 385-390, 462-466, 491-495, 503-507, 517-522, 526-531`）
都经过它。

其余复数运算符族：`f2c_c8` 与标量（`common.h:354-399`）、比较（`common.h:401-451`）、
`f2c_c16` 全套（`common.h:474-531`）。`f2c_c16::f2c_c16(const f2c_c8&)` 在
`common.h:469` 定义（在 `f2c_c8` 完整之后），`to_dcomplex` 在 `common.h:471`。

### 2.6 位运算内建

| 函数 | 位置 | 语义 |
|---|---|---|
| `bit_and<T>` / `bit_or<T>` / `bit_xor<T>` | `common.h:780-783` | `constexpr`，**按操作数类型**（避免 `-i8` 下截断） |
| `bit_not<T>` | `common.h:784` | 同上 |
| `bit_iand` / `bit_ior` / `bit_ieor` | `common.h:785-787` | 转发到 and/or/xor |
| `btest<T>(i,pos)` | `common.h:790-792` | 返回 `f2c_l4` |
| `ibclr<T>(i,pos)` | `common.h:795-797` | 清位 |
| `ibset<T>(i,pos)` | `common.h:877-879` | 置位 |
| `ishft<T>(i,shift)` | `common.h:884-896` | 逻辑移位；`|shift| >= bit_size` 返回 0 |
| 混宽重载 | `common.h:902-930`（btest/ibclr/ibset/ishft） | shift/pos 为普通整型字面量；`ishft` 结果取 `common_type<T,S>` |
| 混宽 `bit_*` | `common.h:934-969` | 结果取 `common_type<T,S>` |

### 2.7 算术 IF 的三分支（无符号域）

```cpp
template<typename A, typename B> bool arith_if_neg (A a, B b);  // common.h:850-861
template<typename A, typename B> bool arith_if_zero(A a, B b);  // common.h:862-873
```

整型时在**无符号域**计算差再转回，避免 C++ 有符号溢出 UB（`common.h:799-836` 注释云云，
`std::make_unsigned` 分支可证）。实数走普通符号（`common.h:858-859`）。
`arith_operand`（`common.h:837-848`）读出代理类型的 `value_type`，使
`common_ref<T>`/`std::common_type` 不产生错误结果。

### 2.8 Hollerith 常量

```cpp
template<typename T,int N> constexpr T hollerith(const char (&s)[N]);  // 整型：common.h:979-992
template<typename T,int N> T          hollerith(const char (&s)[N]);  // 浮点：common.h:994-1003
```

小端字节打包，不足者**空格 (0x20) 填充**（`common.h:987-990, 999`）。

### 2.9 `common_ref<T>` —— COMMON 成员代理

```cpp
template<typename T> struct common_ref {          // common.h:571-639
    using value_type = T;                          // common.h:572
    T* _ptr;                                       // common.h:573
    common_ref();                                  // common.h:575
    void _bind(char* base, int& offset);           // common.h:578-581
    operator T&(); operator const T&() const;      // common.h:584-585
    T& operator=(const T& v);                      // common.h:586
    common_ref& operator=(const common_ref&);      // common.h:591-594  值拷贝，非指针拷贝
    template<typename U> common_ref& operator=(const common_ref<U>&); // common.h:601-604
    explicit operator bool() const;                // common.h:607
    T* operator&();                                // common.h:610
    template<typename U=T> auto len() const;       // common.h:615
    template<typename U=T> auto operator()(std::initializer_list<int>) const; // common.h:625-633
};
template<typename T> struct is_common_ref;         // common.h:663-664
```

配套自由函数：`pow_int`（`common.h:643-646`）、`operator==`/`!=`（`common.h:677-700`，
SFINAE 约束非代理侧）、logical 运算符（`common.h:706-769`，`f2c_l4` 与 `f2c_l8` 各一套）。

### 2.10 `f2c_arg` —— ABI `void*` 参数助手

```cpp
template<typename T, typename = void> struct f2c_has_data_ptr;  // common.h:1093-1097
template<typename T,...> void* f2c_arg(T&& val);                // const char*/char*：common.h:1115-1120
template<size_t N>       void* f2c_arg(const char (&val)[N]);   // 字符串字面量：common.h:1121-1124
template<typename T,...> void* f2c_arg(T&& val);                // 标量 → &val：common.h:1138-1144
template<typename T,...> void* f2c_arg(T&& val);                // 有 data() 的 → val.data()：common.h:1147-1151
```

临时量生命周期由 full-expression 保证（`common.h:1126-1137` 注释云云，语言规则可证）。
**不得**用"运行时每类型槽位"来"修"疑似悬垂——注释云云该做法曾把 `FIB(15)` 从 610 变成 26，
代码未证实。

### 2.11 其它

| 名字 | 位置 | 说明 |
|---|---|---|
| `f2c_strcpy(dst,dst_len,src,src_len)` | `common.h:39-43` | 空格填充的字符拷贝 |
| `present_(const void*)` | `common.h:540` | 可选参数是否在场（gfortran 以空指针传缺省） |
| `common_binder` | `common.h:1008-1019` | `F2C_COMMON` 的逗号链 |
| `detail::int_sink` | `common.h:1029-1049` | INQUIRE 整型目标（按声明宽度写回） |
| `detail::logical_sink` | `common.h:1054-1069` | INQUIRE 逻辑目标 |
| `f2c_implied_do.h` 的 include 点 | `common.h:543` | —— |

---

## 3. `fortran_string.h` —— CHARACTER 家族

### 3.1 类型总览

| 类型 | 模板参数 | 位置 | 职责 |
|---|---|---|---|
| `substr_proxy<S>` | `S` = 拥有者类型（可 const） | `fortran_string.h:77-200` | Fortran `s(lo:hi)` 可读可写窗口 |
| `fstring<N>` | `N` = 编译期声明长度 | `fortran_string.h:204-620` | 定长 CHARACTER |
| `fstring_view` | 无 | `fortran_string.h:632-956` | CHARACTER*(*) 非拥有视图（可变） |
| `fstrs_view` | 无 | `fortran_string.h:993-1089` | 元素长度为**运行期值**的 CHARACTER 数组视图 |
| `fstring_dyn` | 无 | `fortran_string.h:1100-1341` | CHARACTER(LEN=:), ALLOCATABLE（拥有 `std::string`） |
| `fortran_char` | 无 | `fortran_string.h:1379-1561` | 延迟长度模块 CHARACTER 的**本机描述符镜像** |

### 3.2 空格填充与切片语义（单一权威）

- `fortran_str_compare(a,alen,b,blen)`（`fortran_string.h:27-36`）：短侧按空格补齐到长者，
  逐字节比较。被所有比较路径调用。
- `substr_bounds(il, cap, lo, hi)`（`fortran_string.h:43-53`）：把 emitter 的 `{lo,hi}` 记法
  转成 1-based `(lo,hi)`；`hi == -1` 表示"到尾"（`s(3:)` → `s({3,-1})`）；
  `hi==0` 是**真实边界**（`s(1:0)` 为空），`hi<lo` 归一为空。

> 注：`substr_bounds` 与 `array_v2.h` 的 `_as_range` 都把 `{...}` 归一，且
> `fstring<N>` / `fstring_view` / `fstring_dyn` / `fortran_char` 各自有一份 `operator()`
> 重载——这是**必要的重复**，因为 braced-init-list 不参与模板实参推导
> （`fortran_string.h:41-42` 明确说明）。

### 3.3 `fstring<N>` 公共 API

| 签名 | 位置 | 语义 |
|---|---|---|
| `constexpr fstring()` | `fortran_string.h:230-235` | 零填充（非空格） |
| `constexpr fstring(const char* s)` | `237-245` | 空格填充到 N |
| `fstring(const std::string&)` | `247-251` | 空格填充 |
| `constexpr fstring(char c)` | `255-258` | 首字符 c，余空格 |
| `static constexpr size_t capacity()` | `262` | 返回 N |
| `size_t size()` / `size_t len()` | `265` / `268` | 声明长度 = N |
| `size_t len_trim()` | `271-275` | 去尾空格长度 |
| `char& operator()(size_t i)` / `char operator()(size_t i) const` | `280-287` | 1-based 单字符 |
| `char& at(size_t)` / `char at(size_t) const` | `289-290` | —— |
| `substr_proxy<fstring<N>> operator()(std::initializer_list<int>)` | `295-298` | 段（可写） |
| `substr_proxy<const fstring<N>> operator()(std::initializer_list<int>) const` | `299-302` | 段（只读） |
| `std::string substr(size_t i,size_t j) const` | `307-315` | 子串值 |
| `std::string substr_from(size_t i) const` | `318-320` | `s(i:)` |
| `fstring<N> trim() const` | `323-329` | 去尾空格副本 |
| `template<size_t M> fstring<N+M> operator+(const fstring<M>&) const` | `333-339` | `//` 拼接 |
| `friend std::string operator+(const fstring&,const char*)` 等 5 个 | `342-381` | 与 `char*`/`char`/`std::string` 混拼 |
| `fstring& operator=(char c)` | `386-390` | 空格填充后置首字符 |
| `fstring& operator=(const fstring_view&)` | `393`（定义在 `2173`） | —— |
| `fstring& operator=(const char*)` | `395-403` | —— |
| `fstring& operator=(const std::string&)` | `405-410` | —— |
| `operator const char*() const` | `413` | 隐式转 C 串（**可能非 NUL 结尾**） |
| `operator void*() const` | `416` | 供 `void*` ABI |
| `char& flat_elem(size_t)` / `const char& flat_elem(size_t) const` | `419-420` | 0-based |
| `template<size_t M> fstring& operator=(const fstring<M>&)` | `423-429` | 截断/补齐 |
| `write_substr(lo,hi,const char*)` | `435-438` | 子串赋值 |
| `write_substr(lo,hi,const char*,size_t)` | `440-450` | 余位**空格填充** |
| `template<size_t M> write_substr(lo,hi,const fstring<M>&)` | `453-456` | —— |
| `write_substr(lo,hi,char)` | `459-465` | 余位空格 |
| `write_substr(lo,hi,const std::string&)` | `468-470` | —— |
| `write_substr(lo,hi,const fstring_view&)` | `473`（定义在 `2184`） | —— |
| `static int fortran_compare(...)` | `479-482` | 转发 `fortran_str_compare` |
| 同型比较 `< <= > >= == !=` | `493-510` | 整 N 字节 `memcmp`（含内嵌 NUL，更快） |
| 跨型比较模板（6 个） | `513-536` | 空格填充语义 |
| 与 `const char*` 比较（6 个） | `540-562` | —— |
| 与 `char` 比较（6 个） | `566-587` | 1 字符按空格补齐到 N |
| `std::string to_string() const` | `592-594` | TRIM 语义 |
| `const char* c_str() const` | `597-601` | **可能非 NUL 结尾** |
| `void c_str_copy(char*,size_t) const` | `604-609` | NUL 结尾副本 |
| `const char* data() const` / `char* data()` | `612-613` | —— |
| 私有 `char data_[N ? N : 1]` | `619` | N=0 时仍保留 1 字节 |

### 3.4 `fstring_view` 公共 API

| 签名 | 位置 |
|---|---|
| `fstring_view()` / `fstring_view(char*,size_t)` / `fstring_view(const char*,size_t)` | `634-636` |
| `data()` / `capacity()` / `len()` / `size()` | `639-644` |
| `len_trim()` / `trim()` | `647-658` |
| `operator+`（view/`std::string`/`char`/`fstring<M>` 及反向） | `673-712` |
| `substr(i,j)` / `substr_from(i)` | `715-728` |
| `to_string()` | `731-733` |
| `char operator()(size_t) const` | `736-739` |
| `char& operator()(size_t)` | `742-747`（越界返回静态 dummy） |
| `substr_proxy<fstring_view> operator()(std::initializer_list<int>)` | `750-753` |
| `fstring_view flat_elem(size_t)` | `758-765`（0-based，元素长度 = len_） |
| `void assign(const char*,size_t)` | `770-776`（空格填充） |
| `operator=`（view / `fstring<M>` / `fstring_dyn`(在 `1343`) / `char` / `const char*` / `std::string`） | `779-816` |
| 比较族（同型 / `const char*` / `fstring<M>` / `char`） | `824-915` |
| `write_substr`（char*+n / char / `std::string`） | `920-951` |

### 3.5 其它字符串类

- **`fstrs_view`**（`fortran_string.h:993-1089`）：`operator()(int i)` 返回元素
  `fstring_view`（1-based，`1007-1009`）；嵌套 `struct section`（`1019-1058`）处理
  `X(1:N)='ab'` 的**整元素广播**；`operator` 转换到 `fstring_view`（`1076`）。
- **`fstring_dyn`**（`1100-1341`）：`resize(n)`（`1109`，空格填充）、`len/size/capacity`
  （`1112-1114`）、`len_trim/trim`（`1117-1126`）、`operator()`（`1132-1139`）、
  `assign`（`1160-1165`）、`operator=`（`1167-1196`）、`write_substr`（`1200-1219`）、
  比较族（`1228-1300`）。存储为 `std::string data_`。
- **`fortran_char`**（`1379-1561`）：**布局随编译器翻转**——ifort 下
  `{void* data_; size_t len_;}`，gfortran 下 `{size_t len_; void* data_;}`
  （`1381-1387`）。`resize` 用 `std::realloc`（`1402-1408`）、`deallocate` 用
  `std::free` 并置空 `data_`（`1418-1421`）。`allocated(const fortran_char&)`
  在 `2095-2097`。

### 3.6 自由函数（内建）

| 函数 | 位置 | 语义 |
|---|---|---|
| `assign(fstring<N>&, const fstring_view&)` | `1566-1572` | —— |
| `adjustl(fstring<N>)` / `adjstr(fstring<N>)` | `1587-1588` / `1610-1611` | ADJUSTL/ADJUSTR |
| `adjustl(std::string)` / `adjstr(std::string)` | `1633-1645` | —— |
| `template<typename R=f2c_i4> R index(...)` | 多组重载：`1660-1877` | INDEX，未找到返回 0，空针返回 1 |
| `template<size_t N> f2c_i4 scan(s,set,back)` | `1883-1905` | SCAN |
| `template<size_t N> f2c_i4 verify(s,set,back)` | `1909-1934` | VERIFY |
| `template<typename R> R ichar(char/cstring/view)` | `1945-1960` | ICHAR |
| `fstring<1> fchar(f2c_i4)` / `char char_to_char(f2c_i4)` | `1962-1969` | ACHAR |
| `lge/lgt/lle/llt(fstring<N>,fstring<M>)` | `1976-1999` | 词典比较 |
| `lnblnk(fstring<N>)` / `lnblnk(const char*,f2c_i4)` | `2004-2019` | 末非空格位置 |
| `index_raw(s,slen,sub,sublen)` | `2026-2037` | 裸指针版 INDEX |
| `len_trim(...)`（`std::string`/`fstring<N>`/`fstring_dyn`/`fortran_char`/`fstring_view`/`common_ref<T>`） | `2044-2088` | 结果类型 `R` 由调用者指定 |
| `len(...)`（view/dyn/fortran_char/`fstring<N>`/`arr<fstring<N>,ND>`/C 数组/`farrs`/`farrs_view`/`std::string`/`const char*`） | `2106-2166` | LEN |
| `getenv` / `get_environment_variable` / `getarg` / `get_command_argument` / `system` | `2191-2360` | 环境与命令行 |
| `operator+` / 比较的镜像重载 | `2367-2474` | 左操作数非字符串的情形 |
| `date` / `time` | `2477-2502` | —— |
| `date_and_time`（view 版 / `fstring` 版） | `2504-2550` | —— |
| `idate` / `itime` | `2555-2580` | —— |
| `trim(fstring_view/fstring_dyn/fortran_char/fstring<N>)` | `2583-2598` | TRIM |
| `operator+(A,B)` 通用拼接 | `2668-2675` | 通过 `_concat_operand`（`2657-2666`，按**声明长度**取字符，防越界） |

---

## 4. array 家族

### 4.1 `array_dispatch.h` —— 名字与实现的绑定

`f2c::array<T,N,Spec...>` 是**别名模板**，按 `Spec...` 分派（`array_dispatch.h:82-103`）：

| 别名 | 分派到 | 行 |
|---|---|---|
| `array<T,N>` | `arr<T,N>` | `83` |
| `array<T,N,abi>` | `fortran_array<T,N>` | `86` |
| `array<T,N,ext<V...>>` | `farrs_view<T,V...>` | `89-93` |
| `array<T,N,ext<V...>,own>` | `farrs<T,V...>` | `96-100` |

标记类型：`struct abi {}`（`63`）、`struct own {}`（`67`）、`template<int...V> struct ext`
（`74-79`，含 `static_assert(sizeof...(V)%2==0)`）。`ext::rank`（`78`）。

**契约（`static_assert` 钉死）**：

```cpp
static_assert(std::is_same_v<array<double,2>, arr<double,2>>);              // :107-108
static_assert(std::is_same_v<array<double,2,abi>, fortran_array<double,2>>);// :109-110
static_assert(std::is_same_v<array<double,3,ext<6,48,4,1,1,1>>, farrs_view<double,6,48,4,1,1,1>>); // :111-113
static_assert(std::is_same_v<array<double,3,ext<6,48,4,1,1,1>,own>, farrs<double,6,48,4,1,1,1>>);  // :114-116
static_assert(sizeof(array<double,2>) == sizeof(arr<double,2>));            // :118-119
```

即：**别名必须是实现类本身**，不能是包装（多一个成员会破坏 `-fno-strict-aliasing` 下的
偏移折叠——`array_dispatch.h:40-44` 注释云云，`static_assert` 可证同一性）。

### 4.2 `arr<T,N>` —— 统一数组（拥有 / 视图）

定义于 `array_v2.h:258-~2300`。

**数据成员**

| 成员 | 声明 | 位置 |
|---|---|---|
| `using Storage = std::vector<T,_no_init_allocator<T>>` | | `array_v2.h:272` |
| `Storage _data` | 拥有存储 | `274` |
| `T* _view_ptr` | 非空 = 非拥有视图 | `275` |
| `bool _owns` | 视图重绑时置 false | `276` |
| `T* _p` | 统一数据指针（拥有→`_data.data()`，视图→`_view_ptr`） | `277-280` |
| `std::array<int,N> _dims` | 各维长度 | `281` |
| `std::array<int,N> _lb` | 各维下界 | `282` |

`_is_view()` 定义为 `_view_ptr != nullptr`（`array_v2.h:472`）。

**构造/赋值**

| 签名 | 位置 | 语义 |
|---|---|---|
| `arr()` | `285` | `_lb.fill(1)`，`_p=_data.data()` |
| `arr(const arr& o)` | `296-306` | **自定义拷贝**：视图直接复制指针；拥有用 `_bulk_copy` |
| `arr(arr&&) noexcept` | `307-312` | move 后把源置为安全空拥有 |
| `arr& operator=(const arr&)` | `314-342` | 视图→写入视图内存；拥有→`_bulk_copy` |
| `explicit arr(std::array<int,N> dims)` | `353-358` | **不初始化**（对应 gfortran 无 `-finit-local-zero`） |
| `arr(std::array<int,N> dims, std::array<int,N> lb)` | `365-369` | 非 1 下界 |
| `template<typename...D> explicit arr(D... dims)` | `373-379` | 变参维度（不初始化） |
| `template<typename U=T,...> arr(int d1, U fill_val)`（N==1 元素型） | `383-390` | 填充构造 |
| `template<typename U=T,...> arr(int d1, const U& fill_val)`（N==1 非元素型） | `391-398` | 填充构造 |
| `template<typename U=T,...> arr(std::array<int,N> dims, const U& fill_val)`（N≥2） | `410-418` | `--finit-local-zero` 用 |
| `arr(std::initializer_list<T> il)` | `421-426` | 1D |
| `arr(std::array<int,N> dims, std::initializer_list<T>)` | `432-441` | **DATA 语义：先零填充再拷贝列主序列** |
| `arr(const T* src, std::array<int,N> dims)` | `444-450` | 拷贝 |
| `arr(T* src, std::array<int,N> dims)` | `453-454` | 非拥有视图 |
| `template<int M=N,...> arr(T* src, int cnt)`（N==1） | `460-461` | 裸 C 数组段视图 |
| `arr(T* src, std::array<int,N> dims, std::array<int,N> lb)` | `464-465` | 视图 + 下界 |
| `arr(Storage&& data, std::array<int,N> dims)` | `468-469` | move 存储 |

**访问与形状**

| 签名 | 位置 | 语义 |
|---|---|---|
| `T& operator()(int i)` / `const T& ... const` | `515-535` | 1-based + `_lb[0]`；拥有路径有负索引 sink |
| `template<typename...I,...> T& operator()(I... idx)` | `546-575` | 变参 N 维列主序偏移 |
| `auto operator()(A1 x1)`（open tag） | `625-629` | `B(:)` 段 |
| `auto operator()(A... a)`（全裸、至少一 tag） | `642-649` | `B(2,:)` 段 |
| 段重载族（`F2C_SEC_B`/模板槽组合，arity 1–5） | `651-997` | 段，返回 `arrs_section` 或 `slice_proxy` |
| `T& flat_elem(int)` / `const T& flat_elem(int) const` | `1008-1009` | 0-based 平铺（标注 DEPRECATED） |
| `int capacity() const` | `1242-1247` | 视图/空拥有按 `_dims` 乘积；否则 `_data.size()` |
| `int size() const` | `1248` | = capacity |
| `const T* data() const` / `T* data()` | `1249-1250` | 返回 `_p` |
| `void set_ptr(T*, std::array<int,N>)` | `1255-1261` | 视图重绑（Cray pointer） |
| `void set_ptr(T*)` | `1264-1268` | 仅重绑指针 |
| `int resize(int n)` | `1271-1275` | 仅拥有；视图返回 1 |
| `void resize_each(size_t n)` | `1283-1286` | CHARACTER 自动长度数组：每元素 `resize(n)` |
| `void clear()` | `1287` | 视图无操作 |
| `void deallocate()` | `1290` | = clear |
| `void nullify()` | `1291-1296` | 视图置空 |
| `void bind_to(const arr<T,N>& src)` | `1299-1305` | `p => target` |
| `void bind_slice(arr<T,1>& src, range r)`（N==1） | `1308-1316` | `p => a(lo:hi)` |
| `template<typename...Dims> int resize(first,...)` | `1321-1335` | 多维 ALLOCATE，`static_assert` 参数数 == N |
| `int extent(int dim) const` | `1346` | —— |
| `const std::array<int,N>& shape() const` | `1347` | —— |
| `int lbound(int dim) const` / `void set_lbound(int,val)` | `1348-1349` | —— |
| `const std::array<int,N>& dims() const` | `1350` | —— |
| `T* operator&()` / `const T* operator&() const` | `1353-1354` | 返回 `data()`（ABI `&arr`） |
| `void _bind(char* base, int& offset)` | `1357-...` | COMMON 绑定 |

**赋值语义**

| 签名 | 位置 | 语义 |
|---|---|---|
| `template<typename U> arr& operator=(const arr<U,N>&)` | `1012-1020` | 跨元素类型，取较小容量 |
| `template<int M,typename U,...> arr& operator=(const arr<U,M>&)` | `1041-1050` | 跨秩，线性拷贝 |
| `template<typename V,...> arr& operator=(const V&)` | `1060-1072` | 经 `to_arr()` 的任意数组操作数 |
| `template<typename U=T,...> void operator=(U val)` | `1075-1079` | 标量广播 |
| `template<typename U=T,...> void operator=(const U&)` | `1084-1089` | 非算术元素标量广播 |
| `void operator=(std::initializer_list<T>)` | `1093-1102` | 1D 拥有可 resize |
| `template<typename Func> arr& operator=(const implied_do<Func>&)` | `1105-1116` | 隐含 DO |
| `template<typename ValT> arr& operator=(const implied_do_ref<ValT>&)` | `1118-1129` | —— |
| `arr& operator=(const arrs_section_scalar_op<...>&)` | `1146-1159` | 融合写入 |
| `arr& operator=(const arr_accum_section<...>&)` | `1178-1227` | 融合累加（含连续段快路径） |
| `template<typename E,...> arr_accum_section<...> operator+(...)` | `1166-1171` | 惰性 `arr + sec*k` |
| `template<typename E,...> arr_accum_section<...> operator-(...)` | `1172-1177` | 惰性 `arr - sec*k` |

**其它成员**：`_bulk_copy`（`477-485`，trivially copyable 用 `memcpy`）、`to_arr()`
（`493`，返回 `*this`）、`_shape_of()`（`1339-1344`）、`_storage_odo`（`1230-1239`）、
`slice`（`1934-1973`）、`slice_stride`（`1973`）、`row`/`col`（`2146-2201`）、
`_bound_of`（`1892-1901`）、`_slice_proxy_of`（`1919`）、`shrink_to_fit`（`1317`）、
`resize_if_needed`（`1318`）、`_is_view`（`472`）。

### 4.3 `_no_init_allocator<T>`

```cpp
template<typename T> struct _no_init_allocator {          // array_v2.h:231-256
    using value_type = T;                                  // :233
    _no_init_allocator() = default;                        // :234
    template<typename U> _no_init_allocator(const _no_init_allocator<U>&) noexcept; // :235-236
    template<typename U> struct rebind { using other = _no_init_allocator<U>; };    // :240-241
    T* allocate(std::size_t n);                            // :243-245  ::operator new
    void deallocate(T* p, std::size_t) noexcept;           // :246       ::operator delete
    template<typename U,typename...Args> void construct(U* p, Args&&...);           // :248-252
    bool operator==(const _no_init_allocator&) const noexcept;  // :254
    bool operator!=(const _no_init_allocator&) const noexcept;  // :255
};
```

`construct` 的语义是契约要点：**无参时 `::new (p) U;`（默认初始化，不 memset）**；
有参时完美转发（`array_v2.h:249-251`）。这使 `std::vector::resize` 不再对每个元素
value-initialize（即 memset）——`array_v2.h:221-225` 注释云云，`construct` 的实现可证。

### 4.4 `farrs<T,Spec...>` —— 静态形状 + 内联存储

`array_v2.h:2306-2491`。

| 项 | 位置 | 说明 |
|---|---|---|
| `static_assert(sizeof...(Spec)>=2 && %2==0)` | `2311-2312` | 长度成对 |
| `R = sizeof...(Spec)/2` | `2313` | 秩 |
| `constexpr int _off<D>(const int*)` | `2318-2321` | **编译期**偏移折叠 |
| `constexpr int _total` | `2327` | 元素总数 |
| **唯一数据成员** `T _buf[_total>0?_total:1]{}` | `2338` | 符号即平板数据（offset 0） |
| `T& operator()(I... idx)` | `2343-2353` | `always_inline`，编译期折叠 |
| `rank/extent/lbound/size/capacity/_is_view` | `2362-2367` | `_is_view()` 返回 false |
| `data()` | `2368-2369` | —— |
| `fill(const T&)` | `2375` | —— |
| `set_lbound(int,int)` / `set_ptr(T*)` | `2382` / `2386` | 空操作（统一接口） |
| `to_arr()` | `2395-2396` | 转发到临时非拥有 `arr` |
| `slice`/`slice_stride`/`row`/`col` | `2397-2414` | 转发 |
| `flat_elem` | `2415-2416` | —— |
| `operator=`（泛型 / init_list / 拷贝） | `2417-2436` | 拷贝写元素 |
| `operator+=` / `operator-=` | `2437-2442` | 转发 |
| 段记法宏 `F2C_FARRS_SEC_OP1/2/3` | `2455-2483` | —— |
| `static range _as_range(...)` | `2445-2454` | —— |
| 私有 `_as_arr()` | `2486-2490` | —— |

### 4.5 `farrs_view<T,Spec...>` —— 静态形状视图

`array_v2.h:2505-2739`。与 `farrs` 同 extents/lb，唯一数据成员为 `T* _p`（`2524`）。

| 项 | 位置 |
|---|---|
| `static_assert(...)` | `2507-2508` |
| `T* operator&()` | `2571-2572`（**返回数组首址，不是视图对象地址**） |
| `operator()` 元素访问（`always_inline`） | `2528-2539` |
| `to_arr()` / `slice` / `row` / `col` / `flat_elem` | `2586-2607` |
| `operator=`（泛型） | `2608-2610` |
| `operator+=/-=/*=//=` | `2617-2624` |
| 段记法宏 `F2C_VIEW_SEC_OP1..5` + 实例化 | `2642-2725` |
| 变参元素/切片段 | `2727-2730` |
| 私有 `_as_arr()` | `2732-2736` |

`farrs_view::operator&` 的语义是 bug 修复的落点：`&view` 必须是**数组首址**，否则被调方
拿到视图对象地址、把指针当数据写（`array_v2.h:2556-2570` 注释云云，`return data()` 可证）。

### 4.6 逐元素算子（按 `to_arr()` 键控）

| 名字 | 位置 | 备注 |
|---|---|---|
| `operator+ - * /`（任意两个有 `to_arr()` 的操作数） | `2748-2759` | 转发到 `_arr_ew_*` |
| `_is_arrs_section_v` trait | `2767-2774` | 排除段节点的通用路由 |
| `operator-(const A&)` 一元负 | `2786-2788` | 排除段 |
| 标量算子的通用转发 | `2790-2821` | 排除段 |
| `F2C_ARR_EW_BINOP` 宏 → `_arr_ew_add/sub/mul/div` | `2828-2844` | `__restrict` 三指针循环 |
| `_arr_ew_neg` | `2846-2854` | —— |
| `F2C_ARR_SCALAR_OP` 宏 → `arr OP scalar` | `2858-2876` | —— |
| 标量在左 `s + arr` / `s * arr` | `2889-2896` | —— |
| `F2C_ARR_CMP_OP` → 返回 `arr<f2c_l4,N>` | `2905-2923` | 真值取 `F2C_LOGICAL_TRUE_4` |
| `F2C_ARR_CMP_SCALAR_OP` | `2926-2946` | —— |
| 标量在左的比较 | `2950-2967` | —— |
| `vector_subscript`（`f2c_i4`/`f2c_i8` 索引） | `2971-2988` | —— |
| 别名 `arr1d_v2`/`arr2d_v2`/`arr3d_v2` | `2991-2993` | —— |
| `associated(arr)` / `allocated(arr)` | `3004-3016` | 按 `capacity()>0` |

### 4.7 段与惰性表达式

| 类型 | 位置 | 说明 |
|---|---|---|
| `range` | `array_v2.h:24-30` | `{start,end,step}` |
| `arrs_section<T,R>` | `3585-~3944` | 段：`(T* base, off[], step[], cnt[], ext[])`（`3587-3593`） |
| `arrs_section_scalar_op<T,R,E,S,Op,Rev>` | `3946-4027` | 单叶惰性标量链 |
| `arrs_section_scalar_op2<T,R,E,S,SOp,SRev,Op>` | `4037-4064` | 双叶（+/-） |
| `arr_accum_section<T,N,R,E,S,SOp,SRev,Op>` | `123-139` | 惰性累加 |
| `_sec_odo<R>` | `3528-~3583` | 通用列主序里程表 |
| `_sec_walk2` / `_sec_walk2_ok` | `3486-3502` | 两段锁步走（嵌套循环，可向量化） |
| `_sec_walk3` / `_sec_walk3_ok` | `3506-3523` | 三段锁步 |
| `_sec_scan` | `4071-...` | 段参数 → `(off,step,cnt,ext)` |

`arrs_section` 关键成员：`rank/extent/lbound/size/capacity`（`3595-3599`）、
`data()`（`3607-3627`，`assert` 步长为该维平面步长）、`operator()`（`3630-3636`）、
`flat_elem`（`3637`）、`_count/_read/_step_ptr/_cnt_ptr/_off_ptr`（`3644-3652`）、
`operator=`（泛型 `3655-3667`、init_list `3678-3686`、拷贝含重叠检测 `3687-3702`、
融合表达式 `3704-...`）。

### 4.8 `fixed_arr<T,N>`

`array_v2.h:3413-3431`：`std::array<T,N> _d{}` + `std::array<int,1> _lb={1}`（`3414-3415`）。
用于编译期固定大小的文件作用域 SAVE 局部。成员：`operator()`（`3419-3420`）、
`flat_elem`（`3421-3422`）、`data()`（`3423-3424`）、`size/capacity`（`3425-3426`）、
`setConstant`/`fill`（`3427-3428`）、`operator=`（`3429-3430`）。

---

## 5. `array_intrinsics_v2.h` —— 数组内建

`array_like_rank1<A>`（`array_intrinsics_v2.h:67-69`）是关键公用约束：任何暴露
`data()` + `capacity()` 的 rank-1 形状（`arr`、`fixed_arr`、`ptr_array`）都满足。

| 函数 | 位置 | 语义 |
|---|---|---|
| `abs(const arr<T,N>&)` | `12-18` | 逐元素 |
| `conjg` / `dconjg`（arr 版） | `35-44` | 逐元素共轭 |
| `conjg`/`dconjg`（任意 `to_arr()`） | `50-57` | 转发 |
| `sum(const A&)` | `72-76` | `array_like_rank1` |
| `shape(const arr<T,N>&)` | `82-88` | 返回 `arr<int,1>`，长度 = N |
| `product(const A&)` | `91-95` | —— |
| `maxval` / `minval` | `107-118` | **空数组有定义值**：`∓HUGE` |
| `maxloc` / `minloc`（可带 `dim`） | `127-138` | 1-based |
| `size(const A&, int dim=0)` | `141-144` | —— |
| `dot_product(A,B)` | `147-152` | —— |
| `cblas_*gemm` 声明（`F2C_HAS_CBLAS` 时） | `185-204` | 不 include `cblas.h`，自声明原型 |
| `_mm_portable<T>` | `214-226` | 可移植 ikj 三重循环，`__restrict` |
| `_mm_blas(float/double/f2c_c8/f2c_c16)` | `233-246` | 四类走 CBLAS |
| `static_assert` 复数内存布局 | `273-278` | `offsetof(f2c_c8,i)==sizeof(f2c_r4)` 等 |
| `_mm_kernel<T>` 通用 / 四类特化 | `253-269` | 重载决议选核 |
| `_matmul_2d` / `_matmul_mv` / `_matmul_vm` | `284-320` | 三种 MATMUL 形状 |
| `matmul(...)` 三个公共重载 | `324-329` | 保持名字与签名 |
| `matmul(A,B)` 经 `to_arr()` 的通用转发 | `339-343` | 描述符切片视图可达 |
| `transpose(const arr<T,2>&)` | `350-360` | 纯内存重排 |
| `transpose(A)` 通用转发 | `365-369` | —— |
| `any`/`all`/`count`（`f2c_l4` 与 `f2c_l8` 各一套） | `372-392` | —— |
| `cshift`（无 DIM / 标量 / 数组 SHIFT / 宽整型） | `396-503` | —— |
| `eoshift`（无 DIM / 标量 / 数组 SHIFT / boundary） | `507-601` | —— |
| `pack(a,mask)` + 宽 mask 版 | `607-631` | —— |
| `unpack(vec,mask,fill)` + 宽 mask 版 | `637-665` | —— |
| `pow(arr, I)` / `pow(arr, f2c_r8)` | `668-680` | —— |
| `pow_int(arr, m)` | `683-689` | —— |
| `_reshape_r<R>` | `701-742` | 支持 PAD / ORDER |
| `reshape<R>(...)`（多个重载，含 2D 与 init_list 源） | `743-910` | —— |
| `size_of(const arr<T,N>&)` | `913-916` | 元素数 × `sizeof(T)` |

**MATMUL 的 BLAS 开关作用点**：

- `F2C_NO_BLAS` 定义时 `F2C_HAS_CBLAS = 0`（`array_intrinsics_v2.h:179-182`），
  否则 `= 1` 并声明 CBLAS 原型（`183-205`）。
- `_mm_kernel` 的四个特化只在 `#if F2C_HAS_CBLAS` 内定义（`257-269`），
  因此 `F2C_NO_BLAS` 时全部落到 `_mm_portable`。
- 语言选择（`array_intrinsics_v2.h:162-177` 注释云云，代码可证）：用 **CBLAS** 名而非
  Fortran 入口（`dgemm_`），因为语料自带 netlib BLAS 会定义 `dgemm_`，对象文件定义
  总是胜过库定义、且无诊断。

---

## 6. `intrinsics.h` —— 标量内建

与 Python 侧 `src/intrinsics.py:92` 的 `FORTRAN_INTRINSIC_TO_C` 字典一一对应
（例如 `"SIGN": "f2c::sign"` 见 `src/intrinsics.py:127-129`）。

### 6.1 关键签名

| Fortran 名 | C++ 名 / 签名 | 位置 | 语义 |
|---|---|---|---|
| SIGN | `template<A,B> decay_t<A> sign(A,B)` | `intrinsics.h:43-55` | 结果类型随**第一操作数** |
| DSIGN / ISIGN | `sign_double` / `sign_int` | `25-26` | —— |
| DIM | `dim_real/dim_double/dim_int` | `59-61` | `max(a-b,0)` |
| MOD | `mod_int`（4 个重载）/ `mod_real` / `mod_double` | `65-90` | `b==0` 返回 a |
| MODULO | `modulo_int(f2c_i4/f2c_i8)` | `94-105` | 结果符号随 b |
| NINT | `template<R=f2c_i4,X> R nint(X)` / `nint(X,int)` | `113-119` | 四舍五入，远离零 |
| AINT | `aint_real` / `aint_double` | `123-124` | `std::trunc` |
| ANINT | `anint_real` / `anint_double` / `anint` | `128-129, 150-151` | `std::round` |
| EXPONENT | `template<R,X> R exponent(X)` | `142-147` | `frexp` 指数 |
| ABS | `abs_real/abs_double/abs_int/abs_complex/abs_dcomplex` + `abs` 重载 | `155-182` | 复数用 `std::hypot`（防溢出） |
| MAX/MIN | `max_int/min_int/max_real/...` + 变参 | `189-231` | 变参用哨兵避免零长数组 |
| MAX0/MIN0/AMAX0/…/DMAX1 | 各重载 + 变参 | `239-262` | F77 具体名 |
| DBLE | `dble(...)` 全类型重载 | `267-281` | —— |
| CMPLX/DCMPLX | `cmplx_real/cmplx_float/dcmplx/cmplx_double` | `285-310` | `cmplx_float(f2c_c16)` 保留虚部 |
| CONJG | `conjg(f2c_c8/f2c_c16)` / `dconjg` | `314-316` | —— |
| AIMAG/DIMAG | `aimag` / `dimag` | `320-322` | —— |
| REAL | `real(...)` 全类型 + `real(A,K)` | `327-349` | —— |
| CEILING/FLOOR | `template<R,X> R ceiling/floor(X)` | `358-385` | FLOOR 复刻 gfortran 非有限值行为（`377-384`） |
| EXP/LOG/LOG10/SQRT | `*_real` / `*_double` | `391-401` | —— |
| 三角 | `sin/cos/tan/asin/acos/atan/atan2` + 反双曲/双曲 | `405-484` | —— |
| FLOAT/IFIX/IDINT/SNGL/INT | `float_int` / `ifix<R>` / `idint<R>` / `sngl` / `int_real<R>` / `int_double<R>` | `489-499` | —— |
| 复数数学 | `cexp/ccos/csin/clog/csqrt`（c8 与 c16） | `505-562` | 用 `std::complex` |
| ASSOCIATED | `associated(vector/ptr_array/T*/scalar_ptr)` | `566-597` | —— |
| 角度三角 | `atand/cosd/sind/tand` | `602-616` | —— |
| `pow_int<T>` | `constexpr T pow_int(T,f2c_i4)` + `f2c_c8`/`f2c_c16` 特化 | `623-683` | 二进制幂，`INT_MIN` 用 `uint64_t` 防挂死 |
| `pow` | 整数/实数/复数/混宽大量重载 | `690-811` | —— |
| LOC | `template<T> f2c_ptr_int loc(T&)` / `loc(T*)` | `816-828` | —— |
| MALLOC/FREE | `malloc(f2c_ptr_int)` / `free(int64_t)` | `832-839` | —— |
| HUGE/TINY/EPSILON | `template<T> T huge/tiny/epsilon(T)` | `844-861` | 只用类型 |
| RADIX/DIGITS/PRECISION/RANGE/MINEXPONENT/MAXEXPONENT | `model_radix/digits/precision/range/minexponent/maxexponent<R,T>` | `886-923` | 名字加 `model_` 前缀避开 `f2c::range` 类型冲突 |
| SIZEOF | `template<T> size_t size_of(const T&)` | `930-933` | 标量 |
| IARGC | `template<R> R iargc()` | `983-987` | 惰性回退读 `/proc/self/cmdline`（`951-980`） |
| CPU_TIME / SECOND | `cpu_time(T&)` / `second(T&)` | `991-1006` | `std::clock` |
| DATE / TIME | `date(char*,size_t)` / `time(char*,size_t)` | `1009-1020` | —— |
| RANDOM_NUMBER | `random_number(f2c_r4&)` + 模板 | `1023-1037` | `mt19937_64` |
| ETIME | `etime(T*,T*)` 与函数形式 `etime(T*)` | `1050-1073` | —— |
| RAND | `rand(f2c_i4)` | `1077-1079` | Sun/HP 扩展 |
| KIND | `kind(float/double/int/long/long long/const char*)` | `1084-1089` | —— |
| SELECTED_INT_KIND | `selected_int_kind(f2c_i4)` | `1091-1093` | —— |
| IEEE | `f2c_ieee_class` 枚举（`1101-1107`）、`ieee_*` 常量（`1108-1111`）、`ieee_value`（`1113-1122`）、`ieee_is_nan`（`1124-1127`）、`ieee_support_inf/nan`（`1146-1153`） | | —— |

全局状态：`_f2c_argc` / `_f2c_argv`（`937-938`）、`init_command_args`（`940-943`）、
`ensure_command_args`（`951-980`）。

---

## 7. I/O 栈

### 7.1 生成代码的 include 集合

生成代码（`.cpp`/`.h`）的 include 由 emitter 写出（`src/cpp_ir/emitter.py:1241-1242`
与 `1600-1601`）：

```cpp
#include "runtime/common.h"
#include "runtime/abi_mangle.h"
```

随后是 `tu.includes` / `tu.cpp_includes` 里的额外头（`emitter.py:1244-1249`、
`1605-1612`），以及该 TU 自己的头 `#include "<stem>.h"`（`emitter.py:1614`）。
混合构建时先写 `#define F2C_MIXED_BUILD`（`emitter.py:1599`）。

因此：**单个 `common.h` 就是生成代码看到的整个运行时**；`abi_mangle.h` 被显式再包含
（虽然 `common.h:24` 已经包含它），使每个 TU 都自带 `F2C_ABI_*` 宏定义。

### 7.2 `unit_manager.h` —— 单元注册表

**libgfortran 弱符号桥结构体**（gfortran-only，ABI 布局）：
`F2cGfcStParameterCommon`（`unit_manager.h:38-46`）、`F2cGfcStParameterInquire`
（`51-84`）、`F2cGfcStParameterClose`（`124-128`）、`F2cGfcStParameterOpen`（`151-162`）。
宏 `F2C_GFC_CHARACTER1/2`（`48-49`）、`F2C_IOPARM_INQUIRE_*`（`90-107`）、
`F2C_IOPARM_CLOSE_HAS_STATUS`（`130`）、`F2C_IOPARM_OPEN_*`（`164-169`）。

**`UnitInfo`**（`unit_manager.h:463-635`）——每个单元的全部连接状态：

| 字段 | 位置 | 语义 |
|---|---|---|
| `FILE* fp` | `464` | OS 流 |
| `std::string filename/access/form/status` | `465-468` | 连接属性字符串 |
| `bool is_unformatted/is_stream/is_sequential` | `477-479` | **派生标志**（避免每语句 strcasecmp） |
| `std::string blank/position` | `480-481` | —— |
| `int recl` / `int nextrec` | `482-483` | DIRECT |
| `bool is_open/is_internal` | `484-485` | —— |
| `char* internal_buf` / `int internal_len` | `486-487` | INTERNAL 文件 |
| `std::string action/delim` | `488-489` | —— |
| `bool is_adopted` / `int64_t read_offset` | `496-497` | 从 Fortran 运行时接管的流用 pread |
| `bool bof_after_rewind` | `503` | INQUIRE(POS=) 在 REWIND 后答 1 |
| `std::string pad` | `504` | —— |
| `long unformatted_rec_end` | `505` | 末条无格式记录尾 |
| `long seq_trunc_end` | `514` | 顺序写截断守卫 |
| `long fmt_append_pos` | `528` | 纯追加格式化输出位置 |
| `std::vector<unsigned char> unf_buf` / `long unf_buf_file_pos` | `537-538` | 无格式写缓冲 |
| `bool unf_record_active` | `546` | 记录拼装中 |
| `int rd_fgets_mode` | `564` | -1 未定 / 0 fread+rewind / 1 fgets |
| `bool registered_with_fortran` | 见 `567-575` 注释 | 已注册进 Fortran 单元表 |
| `bool fortran_touched` / `long last_published_pos` | `596` / `600` | 乐观 size-cache 门控 |
| `int fortran_runtime_fd` | `585` | 运行时 fd 缓存 |
| `long unf_buf_end() const` | `618-622` | 缓冲逻辑末端 |
| `void set_form(const std::string&)` | `626-629` | 同步 `is_unformatted` |
| `void set_access(const std::string&)` | `630-633` | 同步 `is_stream`/`is_sequential` |

**`class UnitManager`**（`unit_manager.h:637-2585`），单例：

| 方法 | 位置 | 语义 |
|---|---|---|
| `static UnitManager& instance()` | `639-648` | 无 guard 快路径（`_singleton` 常量初始化） |
| `bool is_preconnected(int unit, FILE* = nullptr) const` | `660-665` | 0/5/6 |
| `FILE* preconnected_stream(int) const` | `666-671` | stderr/stdin/stdout |
| `const char* preconnected_name(int) const` | `672-677` | —— |
| `void init_defaults()` | `679-700` | 注册单元 5/6/0 |
| `void register_with_fortran_runtime(...)` | `711-...` | 把 C++ 打开的单元注册进 Fortran |
| `bool open_unit(int unit, const char* filename, const char* access="SEQUENTIAL", const char* form="FORMATTED", const char* status="UNKNOWN", const char* action=nullptr, const char* blank=nullptr, const char* position=nullptr, int recl=0, const char* delim=nullptr, const char* pad=nullptr)` | `1087-1096` | OPEN 核心；未给文件名时用 `fort.<unit>`（`1103-1105`） |
| `void close_unit(int unit, const char* del_status=nullptr)` | `1255` | CLOSE |
| `void flush_unf_buf(int unit)` | `1366` | 无格式缓冲落地 |
| `void flush_all_unf_bufs()` | `1404` | 退出时 |
| `FILE* get_fp(int unit)` | `1411` | —— |
| `void sync_fortran_runtime_connection(int, int64_t pos=-1)` | `810` | —— |
| `void sync_position_to_fortran(int, int64_t pos)` | `877` | 推进运行时位置 |
| `void sync_read_position_to_fortran(int, int64_t pos)` | `939` | 读侧（FLUSH+FSEEK） |
| `void sync_position_from_fortran(int unit)` | `981` | 拉运行时位置 |
| `bool rewind_unit(int unit)` | `2041` | —— |
| `bool backspace_unit(int unit)` | `2095` | —— |
| `void endfile_unit(int unit)` | `2150` | —— |
| `UnitInfo& get_info(int unit)` | `2188-2195` | MRU 缓存；缺失返回 `_empty_info` |
| `UnitInfo* _find_info_ptr(int unit)` | `2204-2211` | MRU 指针 |
| `bool is_adopted_unit(int)` / `bool registered_with_fortran(int)` | `2213-2219` | —— |
| `int64_t adopted_read_offset(int)` / `void set_adopted_read_offset(int,int64_t)` | `2221-2227` | —— |
| `bool at_rewind_pos(int)` / `void clear_rewind_pos(int)` | `2232-2240` | —— |
| `int64_t resync_adopted_read_offset(int)` | 见 `1624`+ | —— |
| `bool is_connected(int unit)` | `1642` | —— |
| `bool can_write(int unit)` | `1651` | —— |
| `const std::unordered_map<int,UnitInfo>& all_units() const` | `1672` | —— |
| `UnitInfo* find_info(int unit)` | `1679` | = `_find_info_ptr` |
| 私有 `static UnitManager& _create()` | `1684` | —— |
| `inline static UnitManager* _singleton` | `2570` | 常量初始化 |
| 私有 `std::unordered_map<int,UnitInfo> units_` | （类内） | 注册表 |

自由函数：`inline UnitManager& units()`（`unit_manager.h:2588`）、
`f2c_sync_position_from_fortran(int)`（`2601-2604`）、
静态析构 `_f2c_flush_unf_bufs_at_exit()`（`2615-2617`）。

### 7.3 `write.h` —— 格式化输出

**编译期常量**：`F2C_SIGD_R4/R8`（`write.h:31-35`，按 `F2C_FC_GFORTRAN` 分支）、
`f2c_write_depth`（`47`）、`active_batched_write`（`57`）、
`_f2c_batch_memstream` 结构（`67-90`）与线程局部实例 `_f2c_batch_ms`（`92`）。

**非有限值规则**：`fortran_nonfinite_text(double,int)`（`write.h:116-128`）——
NaN 忽略符号位、Inf 依次尝试 `"Infinity"`/`"Inf"`、余者星号。

**格式解析缓存**：`ParsedFmt`（`2108-2122`）、`detail::fmt_cache_*`（`2124-2144`）、
`fmt_parse_cache_try_get/find/store`（`2145-2170`）。无数据字面量缓存：
`detail::literal_cache*`（`2182-2204`）、`no_data_literal_bytes`（`2211-2246`）、
`no_data_literal_cached`（`2251-2268`）。

**`struct write_builder`**（`write.h:2270-4270`），核心字段：

| 字段/方法 | 位置 | 语义 |
|---|---|---|
| `FILE* fp` / `FILE* _real_fp` / `bool _batched` | `2271-2273` | 批处理流 |
| `int unit_num` / `const char* fmt` / `const char* advance_val` | `2274-2276` | —— |
| `bool is_unformatted` | `2277` | —— |
| `bool first / prev_char / int item_index / int col_pos` | `2282-2285` | 表控状态 |
| `static constexpr int line_width` | `2287-2292` | ifort 80 / gfortran 4096 |
| `std::string pf_full` + `specs` + `spec_prefixes` | `2295-2297` | 解析结果 |
| `const ParsedFmt* _cached_fmt` + `_specs()`/`_prefixes()` | `2303-2309` | 缓存命中零拷贝 |
| `void _init_write_builder()` | `2395` | —— |
| `void _maybe_start_batching()` / `_flush_batched()` / `_discard_batching()` | `2411/2421/2445` | 批处理 |
| `write_builder(FILE*, const char* fmt, int u=0)` | `2462` | —— |
| 拷贝构造/赋值 = delete | `2484-2485` | —— |
| `write_builder(write_builder&&) noexcept` | `2488` | —— |
| `write_builder& advance(const char*)` | `2524` | ADVANCE= |
| `write_builder& unformatted()` | `2525` | —— |
| `template<typename T> write_builder& iostat(T&)` | `2527` | —— |
| `write_builder& rec(int r)` | `2528` | DIRECT |
| `void _unformatted_begin_record()` / `_unf_append_bytes` | `2577`/`2568` | 无格式缓冲 |
| `void write_one_fmt(const T&)` | `2806` | 格式驱动单项 |
| `void write_one_default(const T&)` | `3208` | 表控驱动单项 |
| `template<typename T> write_builder& operator,(const T (&arr)[N])` | `3497` | C 数组 |
| `operator,` for `std::vector` | `3516` | —— |
| `operator,` for `f2c::arr<T,N>` | `3535` | —— |
| `operator,` for `f2c::fortran_array<T,N>` | `3563` | —— |
| `operator,` for `f2c::ptr_array<T>` | `3586` | —— |
| `operator,` for `f2c::scalar_ptr<T>` | `3606` | —— |
| `operator,` for `implied_do_ref<T>` | `3622` | —— |
| `operator,` for `implied_do<F>` | `3639` | —— |
| `operator,` for `data_var<T>` | `3673` | —— |
| `template<typename T> write_builder& operator,(T val)` | `3684-3743` | **主入口**：无格式/格式化/表控三分支 |
| `operator,` for `const char(&)[N]` | `3746-3758` | 字符串字面量 |
| `operator,` for `const T(&)[N][M]` | `3761-3768` | 二维 C 数组，列主序 |
| `~write_builder()` | `3771-...` | 终结：嵌套抑制、写权限检查（`iostat` 5007/47）、无格式记录标记、批处理落地 |

**工厂函数**：

| 签名 | 位置 |
|---|---|
| `write_builder write(int unit)` | `4271-4285`（自动探测无格式） |
| `write_builder write(int unit, const char* fmt)` | `4287-4291` |
| `struct literal_write_tag` / `inline constexpr literal_write_tag literal` | `4323-4324` |
| `void write(int unit, const char* fmt, literal_write_tag)` | `4325-...`（无数据字面量直发） |
| `write_builder write(int unit, f2c_i4 fmt_val)` | `4362` |
| `write(int unit, const arr<E,N>& fmt_arr)` | `4389` |
| `write(int unit, const fixed_arr<f2c_i4,N>&)` | `4419` |
| `write(int unit, const arr<f2c_r4,N>&)` | `4443` |
| `write(int unit, const fixed_arr<f2c_r4,N>&)` | `4466` |
| `write(int unit, const FmtArr&)` 泛型 | `4507` |
| `void _mark_write_transfer(int unit)` | `4267-4269` |

**INTERNAL WRITE / `sprintf` 族**：

| 名字 | 位置 |
|---|---|
| `struct sprintf_builder<Target>` | `4614-...` |
| `sprintf_builder<Target> sprintf(Target&, const char* fmt)` | `5223-5224` |
| `sprintf(Target&, size_t lo, size_t hi, const char* fmt)` | `5231-5232` |
| `struct sprintf_list_builder<Target>` | `5240` |
| `sprintf_list_builder<Target> sprintf(Target&)` | `5344-5345` |
| `_sprintf_arg` | `5351-5353` |

`~write_builder` 的检查（`write.h:3816-3837`）：`!fp` → `iostat 5007`；无写权限 →
gfortran `5007` / ifort `47`；并丢弃未完成的无格式记录。

### 7.4 `io.h` —— 输入与其它 I/O 语句

**单元常量**：`error_unit=0` / `output_unit=6` / `input_unit=5`（`io.h:40-42`）。

**OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE 构建器**：

| 类型 / 工厂 | 位置 |
|---|---|
| `struct open_builder` | `io.h:171-383` |
| `open_builder(int)` / 拷贝删除 | `187-189` |
| `template<typename T> open_builder& iostat(T&)` | `191-192` |
| `template<typename V> open_builder& newunit(V&)` | `199-212`（从 10 起找空闲） |
| `open_builder& file(const char*/const std::string&/fstring<N>/fstring_view)` | `215-254` |
| `open_builder& status(...)`（4 个重载） | `256-274`+ |
| `inline open_builder open(int unit)` / `open()` | `384` / `389` |
| `struct close_builder` / `close(int)` | `396` / `437` |
| `struct rewind_builder` / `rewind(int)` | `444` / `476` |
| `struct backspace_builder` / `backspace(int)` | `483` / `515` |
| `struct endfile_builder` / `endfile(int)` | `522` / `530` |

**READ**：`ParsedReadFmt`（`552-562`）、`read_fmt_detail`（`563-637`）、
`read_fmt_cache_find/store`（`642-654`）、`fortran_number_to_c`（`676-...`，
D 指数与裸符号指数）、`_cx_tok`（`810`）。

`struct read_builder`（`io.h:972-2747`）关键成员：

| 成员 | 位置 | 语义 |
|---|---|---|
| `bool owns_fp` | `974` | 是否需 fclose |
| `bool is_unformatted` / `int end_label` / `int err_label` | `976-978` | END=/ERR= |
| `bool read_error` / `bool end_of_file` | `980-981` | —— |
| `enum direct_read_err { OK=0, OOB=1, SHORT=2 }` | `990` | —— |
| `int rec_num` / `int unit_num` | `992-993` | —— |
| `int item_index` / `int n_specs` / `bool specs_parsed` | `1003-1011` | —— |
| `int _record_offset` / `_record_len` / `_record_ended_with_nl` | `1043-1050` | 记录缓冲 |
| `int _blank_mode` / `int _scale_factor` | `1053-1054` | BN/BZ/P |
| `int32_t _unformatted_rec_data_size` / `bool _unformatted_rec_marker_read` | `1057-1059` | 无格式标记 |
| `int64_t _pread_base` | `1068` | 采纳流 pread 基点 |
| 构造函数（FILE* / 裸缓冲三参） | `1076` / `1096` | —— |
| `read_builder(read_builder&&) noexcept` / `operator=` | `1122`/`1153` | —— |
| `void _parse_record_breaks()` / `_parse_format_specs()` | `1203`/`1305` | —— |
| `bool ok()` / `bool was_eof()` | `1356-1357` | —— |
| `int _read_sequential_record()` / `_consume_record()` / `_read_next_record()` | `1363`/`1520`/`1565` | —— |
| `read_builder&& rec(int)` / `pos(f2c_i4)` / `unformatted()` | `2612-2618` | —— |
| `read_builder&& end(int)` / `err(int)` / `template<T> iostat(T&)` | `2662-2665` | —— |
| `template<typename Arr> read_builder& operator,(Arr&)` | `2725-...` | 数组 |
| `template<typename T> read_builder& operator,(T&)` | `2775-...` | 主入口 |
| `~read_builder()` | `2475-...` | 终结：EOF/ERR 分支与无处理终止 |

**无处理 EOF 终止**（`io.h:2672-2687`）：当 `end_label==0 && err_label==0 &&
!iostat_ptr.is_bound()` 时调用 `f2c::runtime_error("End of file")`
（`io.h:2686`），退出码由 `stop.h` 决定（gfortran 2 / ifort 24）。

**READ 工厂**：

| 签名 | 位置 |
|---|---|
| `read_builder read(int unit, const char* fmt)` | `2748-2759` |
| `read_builder read(int unit)` | `2762` |
| `read(int unit, const arr<f2c_i4,N>&)` | `2792` |
| `read(int unit, const arr<E,N>&)` | `2823` |
| `read(int unit, const fixed_arr<f2c_i4,N>&)` | `2850` |
| `read(int unit, const arr<f2c_r4,N>&)` | `2875` |
| `read(int unit, const fixed_arr<f2c_r4,N>&)` | `2899` |
| `read(int unit, const FmtArr&)` 泛型 | `2937` |
| `read_builder sscanf(const fstring<N>&, const char* fmt=nullptr)` | `2958-2969` |
| `sscanf(const fstring_view&, ...)` | `2970-2980` |
| `sscanf(const std::string&, ...)` | `2981-2993` |
| `sscanf(const fstring_dyn&, ...)` | `2995-3012` |

INTERNAL READ 走两条路：有 fmt 时直接从源缓冲构造（无 `FILE*`），无 fmt 时用
`fmemopen` 并把 `owns_fp=true`（`io.h:2960-1967` 区域）。

**INQUIRE**：

| 类型 / 工厂 | 位置 |
|---|---|
| `struct inquire_unit_builder` | `io.h:3014-3292` |
| 单向/双向绑定器 `exist/opened/named`（bool/`f2c_l4`/`f2c_l8`） | `3115-3131` |
| `number/recl/nextrec/pos/size`（int/`f2c_i8`） | `3124-3142` |
| 字符串输出 `name/access/sequential/direct/blank/formatted/form/action/position/delim/pad/unformatted/stream(char*,int)` | `3143-3157` |
| `template<typename T> iostat(T&)` | `3158-3159` |
| `inline inquire_unit_builder inquire(int)` | `3293` |
| `struct inquire_file_builder` | `3297-...`（文件尾前） |
| `inquire_file(const char*)` | `3291` |
| `inquire_file(const fstring_view&)` | `3295` |
| `template<size_t N> inquire_file(const fstring<N>&)` | `3302` |

### 7.5 `namelist.h`

| 名字 | 位置 | 语义 |
|---|---|---|
| `struct namelist_write_builder` | `namelist.h:37-100` | 构造打 `&GROUP`，析构打 `/` |
| `add(const char*, T)`（整型 / 浮点 / `fstring<N>` / `const char*`） | `57`/`69`/`80`/`94` | 名字大写化 |
| `struct namelist_read_builder` | `110-390` | 构造跳到 `&GROUP`（`115-138`） |
| `iostat(T&)` | `148-151` | —— |
| `add(const char*, T&)`（整型 `163` / 浮点 `182` / `fstring<N>` `200`） | | 错误码 1/2/3 |
| `add(const char*, arr<fstring<N>>&)` | `237-291` | 支持 `ftn(11)=` 与整段 run/`k*value` |
| 私有 `_subs` / `_find_assign` / `_token` / `_unquote` / `_clean_real` | `296-389` | 按**名字**匹配（不是 `NAME=`） |
| `write_namelist(int, const char*)` | `393-396` | —— |
| `read_namelist(int, const char*)` | `398-401` | —— |

### 7.6 `f2c_implied_do.h`

| 名字 | 位置 | 语义 |
|---|---|---|
| `is_implied_do` / `is_tuple` | `26-28` | trait |
| `visit_implied_value(T&&, Visitor&&)` | `30-42` | 递归展开 |
| `struct implied_do<Func>` | `47-122` | `start/end/step`、`func` |
| `value_type` | `82` | —— |
| `value_type* data() const` | `84-95` | 首次使用时物化（非嵌套时） |
| `for_each(Visitor&&)` | `107-121` | 支持负步长 |
| `implied_do<Func> ido(int,int,Func)` / `ido(int,int,int,Func)` | `126-134` | —— |
| `is_implied_do<implied_do<F>>` 特化 | `138` | —— |
| `struct implied_do_ref<T>` | `143-163` | 改写外部变量 |
| `ido_ref(...)` 两个重载 | `167-175` | —— |
| `is_implied_do<implied_do_ref<T>>` 特化 | `165` | —— |
| `is_implied_do_v<T>` | `177` | —— |

### 7.7 `stop.h`

| 签名 | 位置 | 语义 |
|---|---|---|
| `[[noreturn]] void stop()` | `stop.h:24-26` | 静默退出 0 |
| `[[noreturn]] void stop(int code)` | `28-37` | gfortran 打 `STOP n`，ifort 只打 `n` |
| `[[noreturn]] void stop(const char* msg)` | `42-51` | —— |
| `[[noreturn]] void fortran_error_stop(const char*, int=1)` | `55-64` | `std::abort` |
| `[[noreturn]] void fortran_error_stop(int)` | `66-71` | —— |
| `void fortran_pause(const char* = nullptr)` | `78-95` | 交互等待 |
| `void fortran_pause(int)` | `97-107` | —— |
| `[[noreturn]] void runtime_error(const char* msg)` | `123-135` | gfortran 退出 2 / 否则 24 |

---

## 8. `common_manager.h` —— COMMON block 管理

| 名字 | 位置 | 语义 |
|---|---|---|
| `struct CommonBlockDescriptor` | `common_manager.h:34-48` | `name/memory/size/owned_by_cpp/is_saved/blockdata_init/blockdata_done` |
| `class CommonRegistry` | `52-204` | 单例 |
| `static CommonRegistry& instance()` | `54-57` | —— |
| `template<typename T> T* declare(const std::string&)` | `61-86` | C++ 拥有，零初始化 |
| `template<typename T> bool link(const std::string&, T*)` | `90-115` | Fortran 拥有 |
| `template<typename T> T& get(const std::string&)` | `118-127` | 未注册则 `fprintf`+`abort` |
| `bool has(const std::string&) const` | `130-132` | —— |
| `void* get_raw(const std::string&)` | `135-139` | —— |
| `size_t get_size(const std::string&) const` | `141-145` | —— |
| `void register_blockdata(const std::string&, std::function<void()>)` | `148-156` | —— |
| `void init_all_blockdata()` | `160-178` | —— |
| `template<typename Fn> void for_each(Fn&&) const` | `181-186` | —— |
| `void dump() const` | `189-198` | —— |
| `inline CommonRegistry& common_registry()` | `208-210` | —— |
| `template<typename T> T& f2c_common_get(...)` | `213-216` | —— |
| `template<typename T> T* f2c_common_declare(...)` | `218-221` | —— |
| `template<typename T> bool f2c_common_link(...)` | `223-226` | —— |
| `struct common_block` | `239-256` | 裸 `char*` + 字节偏移 `at<T>(size_t)`（`247-255`） |

**与 Python 侧布局的契约**：`common_block::at<T>(byte_offset)`（`common_manager.h:248-255`）
要求 Python 侧（`src/lowering/common_hir.py` 等）算出的**成员字节偏移**与 Fortran
COMMON 内存布局一致；注册表本身不做布局计算，只按字节偏移存取。模式为：生成代码声明
`extern "C" char com_[N]`，构造 `common_block(com_, sizeof(com_))`，再用
`at<T>(offset)` 取成员（`common_manager.h:234-238` 注释云云，`at` 的实现可证）。

---

## 9. `abi_mangle.h` —— C++ 侧修饰名

| 宏 | 条件 | 展开 | 行 |
|---|---|---|---|
| `F2C_ABI_PROC(name)` | gfortran | `name##_` | `abi_mangle.h:19` |
| `F2C_ABI_MODULE(mod,name)` | gfortran | `__##mod##_MOD_##name` | `20` |
| `F2C_ABI_PROC(name)` | ifort | `name##_` | `27` |
| `F2C_ABI_MODULE(mod,name)` | ifort | `mod##_mp_##name##_` | `28` |
| 默认（未定义任何宏） | —— | 与 gfortran 相同 | `32-35` |
| `F2C_ABI_CHAR_LEN_SYM(mod,name)` | gfortran | `F2C_ABI_MODULE(mod,name) __asm__("_F." #mod "_MOD_" #name)` | `48-50` |
| `F2C_ABI_CHAR_LEN_SYM(mod,name)` | 否则 | `F2C_ABI_MODULE(mod,name)` | `51-53` |
| `F2C_LOGICAL_TRUE_4/8` | ifort | `(-1)` / `(-1LL)` | `77-79` |
| `F2C_LOGICAL_TRUE_4/8` | 否则 | `(1)` / `(1LL)` | `80-82` |

**与 Python 侧的对应**（`src/abi/target.py`）：

- `AbiTarget.mangle(name)`（`src/abi/target.py:394-401`）产出**最终链接符号**文本
  （小写 + `_`）。
- `AbiTarget.proc_symbol(name)`（`target.py:406-413`）产出**源码级** `F2C_ABI_PROC(name)`
  ——生成代码用宏委托给预处理器，一份源码适配所有目标编译器。
- `AbiTarget.module_symbol(module,name)`（`target.py:418-422`）→ `F2C_ABI_MODULE(...)`。
- `AbiTarget.program_entry_symbol()`（`target.py:435-445`）→ `"MAIN__"`。
- `AbiTarget.char_len_module_symbol(module,name)`（`target.py:490-495`）→
  `F2C_ABI_CHAR_LEN_SYM(...)`。
- `src/abi/mangle.py:72-83` 的 `compiler_header_macros` 产出 `-DF2C_ABI_GFORTRAN` /
  `-DF2C_ABI_IFORT` 等（注释云云，代码可证）。

---

## 10. 其余辅助头

### 10.1 `f2c_data.h`

| 名字 | 位置 | 语义 |
|---|---|---|
| `template<typename T> struct data_var` | `f2c_data.h:23-64` | 单值 DATA |
| `using value_type = T; T val;` | `25-26` | —— |
| `data_var()` / `data_var(T)` / 模板构造 | `29-34` | —— |
| `operator T&() / operator const T&() const` | `38-39` | —— |
| `explicit operator bool() const` | `41` | —— |
| `operator=`（T / 模板） | `35, 44-45` | —— |
| `+= -= *= /=` | `48-51` | —— |
| `T* operator&()` / `const T* operator&() const` | `54-55` | —— |
| 比较 `== != < <= > >=` | `58-63` | —— |
| `operator\|\|` / `operator&&`（`data_var<T>`） | `73-83` | 消歧（注释云云） |
| `template<typename T,size_t N> struct data_arr` | `87-98` | 多值 DATA |
| `is_data_var<T>` | `102-103` | trait |

### 10.2 `f2c_scalar_ptr.h`

`template<typename T> struct scalar_ptr`（`f2c_scalar_ptr.h:19-42`）：
`T* ptr_ = nullptr`（`21`）、构造（`23-25`）、`operator=(T*)`/`operator=(nullptr_t)`
（`28-29`）、`operator T&()`/`operator const T&() const`（`32-33`）、`data()`
（`36-37`）、`operator==/!=(nullptr_t)`（`40-41`）。

### 10.3 `f2c_ptr_array.h`

`template<typename T> struct ptr_array`（`f2c_ptr_array.h:26-210`）：
`T* data_` / `std::size_t size_`（`27-28`）；`data()`（`36-37`）、`size()`（`38`）、
`flat_elem`（`40-47`）、`operator()(int)`（`50-57`）、段 `operator()`
（`65-78`，返回 `arr<T,1>` 视图）、`begin/end`（`80-83`）、
`operator=(initializer_list<T>)`（`86-94`）、`assign`（`97-106`）、
`resize`（`109-112`）、`clear`（`115-118`）、`deallocate`（`121-125`）、
`bind_to`（`128-138`）、`bind_slice`（`143-152`）、`nullify`（`158-161`）、
`struct slice_view`（`165-183`）、`slice`（`186-194`）、
**`array_intrinsics_v2` 兼容访问器** `capacity()` / `extent(int)` / `dims()` /
`shape_at(int)`（`206-209`）。

### 10.4 `fortran_descriptor.h`

`template<typename T,int Rank> struct fortran_array`（`fortran_descriptor.h:81-1140`），
POD，布局随编译器（`F2C_ABI_IFORT`，`83-105`）：

- gfortran：`{void* data; ptrdiff_t offset; dtype_t dtype; ptrdiff_t span; dim_t dim[Rank]}`，
  其中 `dtype_t{elem_len,version,rank,type,attribute}`，`dim_t{stride,lbound,ubound}`（`94-104`）。
- ifort：`{void* base_addr; size_t elem_len; 4×ptrdiff_t; dim_t dim[Rank]}`，
  其中 `dim_t{extent,stride_bytes,lower_bound}`（`85-91`）。

| 成员/方法 | 位置 | 语义 |
|---|---|---|
| `_data_ptr/_lbound/_extent/_stride_elems` | `108-135` | 编译器差异屏蔽 |
| `T* base() const` | `138` | —— |
| `ptrdiff_t _elem_span() const` | `150-156` | 用描述符自身 span（**不是** `sizeof(T)`） |
| `T* _elem_ptr(ptrdiff_t) const` | `161-164` | `base + off*span` |
| `ptrdiff_t size() const` | `166-170` | 各维 extent 乘积 |
| `static fortran_array from_contiguous(T*, const ptrdiff_t(&)[Rank], const ptrdiff_t(&)[Rank])` | `186-221` | 调用方侧描述符工厂 |
| `void fill(const T&)` | `228-231` | —— |
| `template<typename A,...> void fill(const A&)` | `241-247` | 数组操作数填充 |
| `void fill(std::initializer_list<T>)` | `255-262` | 数组构造器 |
| `template<typename ValT> void fill(const implied_do_ref<ValT>&)` | `275-283` | 隐含 DO |
| `template<typename ValT> fortran_array& operator=(const implied_do_ref<ValT>&)` | `285-294` | —— |
| `template<int N> void bind_to(arr<T,N>&)` | `315-324` | `p => target` |
| `template<int N> void bind_to(T (&)[N])` | `325-...` | 裸 C 数组 |
| `template<typename Arr,...> void bind_to(Arr&)` | `339-...` | —— |
| `arr<T,Rank> to_arr() const` | `352-...` | 物化 |
| `template<int R> struct slice_view` | `388-690` | 段视图 |
| `int _slice_range_count` / `slice(...)` | `721`/`731` | —— |
| 段 `operator()` 宏族 | `765-786` | —— |
| `_slice_desc_impl` | `849-...` | —— |
| `template<typename...D> int resize(D...)` | `896-902` | ALLOCATE |
| `void set_lbound(int dim_idx, int val)` | `918-928` | gfortran 同时折入 `offset` |
| `void deallocate()` | `935-955` | —— |
| `bool _contig_fast_ok() const` | `971-974` | 连续快路径判定 |
| `T& operator()(int i1)` | `975-982` | —— |
| 变参 `operator()` | `987-1006` | —— |
| `int extent(int) / int lbound(int)` | `1014-1015` | 镜像 `arr` 拼写 |
| 私有 `_dtype_type_code()` | `1028-1033` | —— |
| 私有 `_destroy_elems()` / `_resize_impl(...)` | `1042-1047` / `1053-...` | —— |

**`slice_view<R>`**（`388-690`）关键成员：`_arr` / `_base_off` / 范围数组（`391-393`）、
两个构造函数（`401` / `420`）、`size()`（`432`）、`_each(Fn)`（`444`）、
`operator=`（`arr<T,1>` / 拷贝 / `arr<T,R2>` / 标量 / init_list / 泛型 `to_arr`：`470-540`）、
`to_arr()`（`542-...`）、`value_type` + `_arr_binop`（`627-635`）与各算子（`638-675`）。

自由函数：`dot_product(SV,SV)`（`1146-1154`）、`allocated(fortran_array)`（`1159-1166`）、
`size(fortran_array, int)`（`1175-1179`）、`len(fortran_array<fstring<N>,Rank>)`（`1188-1191`）、
一元 `operator-(fortran_array)`（`1201-1204`）、`abs(fortran_array)`（`1218-1221`）、
`_gfc_bt_code<T>`（`1232-1234`）、`struct array_result<T,Rank>`（`1249-...`，
隐藏首参 ABI 槽）。

**布局字节契约**（`fortran_descriptor.h:20-27` 注释云云，字段声明可证）：
gfortran header 40B、ifx header 48B、dim entry 24B、元素寻址
`data[Σ(idx_k - lbound_k)*stride_elems_k]`。

---

## 11. 生成代码的 include 集合（小结）

1. `#include "runtime/common.h"` —— 唯一运行时入口（`emitter.py:1241`/`1600`）。
2. `#include "runtime/abi_mangle.h"` —— 显式再包含（`emitter.py:1242`/`1601`）。
3. TU 自带的额外 `tu.includes` / `tu.cpp_includes`（`emitter.py:1244-1249`/`1605-1612`）；
   `!` 前缀表示 `#define`，`"..."`/`<...>` 原样输出。
4. 头文件 TU 额外 `#include "<stem>.h"`（`emitter.py:1614`）。
5. 混合构建时先 `#define F2C_MIXED_BUILD`（`emitter.py:1599`）。

运行时的 `common.h` 依赖相对 include `"runtime/abi_mangle.h"`（`common.h:24`），
说明构建系统必须把 `include` 根指向**包含 `runtime/` 的那一级目录**（即 `src/`
或 `cpp_candidates/` 的符号链接父目录）。

---

## 12. 契约与不变式清单（跨头文件）

1. **别名必须是实现类本身**：`f2c::array<T,N>` ≡ `arr<T,N>`（`array_dispatch.h:107-119`
   的 `static_assert`；注意这些断言在 `array_dispatch.h`，**不在** `array_v2.h`）。不得包装。
2. **`arr` 的存储不零初始化**：`_no_init_allocator::construct` 无参时默认初始化
   （`array_v2.h:248-252`）；只有显式 fill 路径才零填充。
3. **`arr::operator&` 返回 `data()`**（`array_v2.h:1353-1354`）；`farrs_view`/`ptr_array`
   同理——`&FortranArray` 是数组首址。
4. **COMMON 成员是 `common_ref<T>` 代理**：值拷贝赋值（`common.h:591-594`），
   `&common_ref` 返回 `_ptr`（`common.h:610`）。
5. **`f2c_arg` 对 `const char*` 返回字符地址**，对数组返回 `data()`，对标量返回 `&val`
   （`common.h:1115-1151`）。
6. **LOGICAL 真值必须取自 `F2C_LOGICAL_TRUE_*`**，任何生产者都不得书写字面 `-1`
   （`common.h:168-169, 228-229`；断言落点见 `array_v2.h:2914, 3006, 3015`）。
7. **格式解析结果按格式文本缓存**（`write.h:2145-2170`、`io.h:642-654`），缓存节点稳定、
   从不 erase，故返回的指针在进程生命周期内有效。
8. **`F2C_NO_BLAS` 关闭 MATMUL 的 CBLAS 路径**（`array_intrinsics_v2.h:179-184`），
   全元素类型走 `_mm_portable`。
9. **单元连接属性只能经 `set_form`/`set_access` 写**（`unit_manager.h:626-633`），
   派生标志与字符串不得分叉。
10. **无处理 READ 越界 EOF 终止程序**（`io.h:2685-2687` → `stop.h:123-135`）。

---

## 13. 待确认（`待确认`）

- `common.h:1157-1159` 注释云云 `F2C_COMMON` 宏"返回括号包裹的临时对象，防止 most vexing
  parse"；宏定义（`common.h:1166`）仅可证"强制 `::` 限定"，"防止 most vexing parse"
  的部分未由代码直接证实。**待确认**。
- `write.h` 的 `~write_builder` 结束行、`sprintf_builder` 的完整成员清单未逐行读完
  （文件 5417 行）；本文覆盖其结构骨架与公共入口，逐成员表**待确认**。
- `io.h:1614` 之后 `read_builder` 的列表/数组 `operator,` 完整重载清单未逐项枚举
  （仅给出主入口与位置）。**待确认**。
- `f2c_l4`/`f2c_l8` 与 Python 侧类型宽度映射的**双向一致性**未在本文验证（属于
  Python 生成侧职责，见 `src/type_mapping.py`）。**待确认**。

---

*本文档基于 `src/runtime/` 当前工作树内容撰写，所有行号以撰写时文件为准。*
