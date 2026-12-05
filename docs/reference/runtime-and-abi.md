# 参考 — 运行时与 ABI

> 运行时头文件在 `src/runtime/`（header-only），ABI 定义在 `src/abi/`，
> Fortran→C++ 类型映射在 `src/type_mapping.py`，内建映射在 `src/intrinsics.py`。
> **per-feature 的语法→C++ 细目以 [`../syntax/`](../syntax/index.md) 为权威**
> （~590 条，55 个文件），本节只给总表与要点。

---

## 1. ABI 策略（一句话）

**所有生成的函数都用 `extern "C"` + `void*` 参数。**
Fortran 调用方可能把 `INTEGER` 传给声明为 `REAL` 的形参（ifort 常见），
`void*` 把类型检查推到运行期，匹配 Fortran 在 ABI 层的弱类型。

```cpp
extern "C" void my_sub_(void* a, void* b) {
    auto& a_ = *static_cast<f2c_r4*>(a);
    // …
}
```

（`docs/reference/compatibility.md:6-21`。）

---

## 2. 名字修饰

### 由 `AbiTarget`（`src/abi/target.py:378-506`）唯一决定

| 方法 | 产出（源码层） |
|---|---|
| `proc_symbol(name)` | `F2C_ABI_PROC(name)` → 宏展开为 `<name>_` |
| `module_symbol(mod, name)` | `F2C_ABI_MODULE(mod, name)` → `__<mod>_MOD_<name>`（gfortran）/ `<mod>_mp_<name>_`（ifort） |
| `program_entry_symbol()` | `MAIN__`（gfortran 与 ifort 都是） |
| `call_symbol` / `declared_symbol` / `global_var_symbol` | 按符号种类选上面几个 |
| `char_len_module_symbol(mod, name)` | `F2C_ABI_CHAR_LEN_SYM(...)`（延迟长度 ALLOCATABLE CHARACTER） |
| `mangle(name)` | lowercase + `_` |
| `safe_ident(name)` | C++ 关键字 / C 库全局名冲突时加 `_` |

`src/runtime/abi_mangle.h` 是这些宏的展开处（`:19-52`）：
`F2C_ABI_PROC(name) → name ## _`；`F2C_ABI_MODULE(mod,name) → __ ## mod ## _MOD_ ## name`。

**为什么不直接写死 linker 名**：生成的**一份源码**要对所有目标编译器成立 ——
所以源码里是**宏调用**，由预处理器按目标展开。
**绝不**手写 `f"{name}_"`（不变量 4）。

### 兼容性表（`docs/reference/compatibility.md:24-45`）

| 编译器 | 平台 | 大小写 | 后缀 | `MY_SUB` |
|---|---|---|---|---|
| gfortran | Linux/Win | lower | `_` | `my_sub_` |
| ifort | Linux | lower | `_` | `my_sub_` |
| ifort | Windows 默认 | UPPER | 无 | `MY_SUB` |

COMMON：`/foo/` → `foo_`；blank COMMON → `__BLNK__` / `_BLNK__`。
已有下划线冲突：`my_sub_` → gfortran `my_sub__`。

---

## 3. 参数传递

| 情形 | 方式 |
|---|---|
| 标量 | 按引用（`void*`） |
| 数组 | 指向首元素的指针，包成 `f2c::arr<T,N>` / `arr_view<T,N>` |
| CHARACTER | 可见实参之后追加**隐藏长度**（`f2c_i4`） |
| Alternate return | 函数返回 `int`（label 索引），0=正常，1=第一个 label… |
| 函数返回值（标量） | C++ `return` |
| CHARACTER 函数 | 隐藏首参（结果 buffer + 长度） |
| COMPLEX 函数 | struct return 或隐藏首参（编译器相关） |

---

## 4. 类型映射

### 关键规则：**每个生成的类型名都带显式宽度**

裸 `INTEGER`/`REAL`/`LOGICAL`/`COMPLEX` 在**转换时**按源 flags（`-i8` → `f2c_i8`）解析，
所以一个生成文件**在任何配置下都编得过**，运行时也不需要宽度宏
（`docs/reference/codegen.md:29-47`）。

| Fortran | C++ (`-i4 -r4`) | C++ (`-i8 -r8`) |
|---|---|---|
| `INTEGER` | `f2c_i4` | `f2c_i8` |
| `REAL` | `f2c_r4` | `f2c_r8` |
| `DOUBLE PRECISION` | `f2c_r8` | `f2c_r8` |
| `COMPLEX` | `f2c_c8` | `f2c_c16` |
| `LOGICAL` | `f2c_l4` | `f2c_l8` |
| `INTEGER*8`, `REAL*4`, … | 显式宽度（flag 无关） |
| `CHARACTER*1` | `char` | `char` |
| `CHARACTER*N`（N>1） | `f2c::fstring<N>` | 同 |

### `common.h` 里的别名（`src/runtime/common.h:58-75,171-241`）

```
f2c_i1/i2/i4/i8/i16      int8/16/32/64/__int128
f2c_r4/r8/r16            float/double/long double
f2c_l1/l2/l4/l8/l16      LOGICAL 各宽度
f2c_ptr_int              intptr_t(Cray pointer / LOC())
```

> `f2c_c8` **永远**用 `f2c_r4` 分量（即使 `REAL8`）；内建里用
> `static_cast<f2c_r4>` 抑制窄化警告（`docs/reference/compatibility.md:81-82`）。
> 隐藏 CHARACTER 长度是 `f2c_i4`。

### 落地形态

| Fortran | C++ |
|---|---|
| `SAVE x` | `static f2c_i4 x = 0;` |
| `PARAMETER N=100` | `const f2c_i4 N = 100;` |
| `DIMENSION A(10,20)` | `f2c::arr<f2c_r4,2> a(10,20);` |
| 索引 | **始终** `operator()`（1-based），**绝不** `operator[]` |
| assumed-size `A(N,*)` | 非拥有视图 `arr<T,2> a(ptr, {n,0});` |
| assumed-shape `A(:,:)` | `f2c::arr_view<T,2> a(ptr, {d1,d2});` |

数组不变量：**列主序、1-based、`operator()`**（`docs/reference/codegen.md:64-104`）。
`common.h:557-558` 有 `F2C_IDX2/F2C_IDX3` 的列主序索引宏。

---

## 5. 运行时头文件（`src/runtime/`）

| 头文件 | 作用 |
|---|---|
| `common.h` | 类型别名（`f2c_i4`…）、平台宏（`F2C_API`）、COMMON binder、格式化宏 |
| `abi_mangle.h` | `F2C_ABI_PROC` / `F2C_ABI_MODULE` / `F2C_ABI_CHAR_LEN_SYM` 的按目标展开 |
| `fortran_string.h` | 定长 `f2c::fstring<N>`、`fstring_view`、空格填充、1-based 切片 |
| `intrinsics.h` | `SIGN`/`DIM`/`MOD`/`MODULO`/`NINT`/`AINT`/… |
| `array.h` / `array_v2.h` / `array_dispatch.h` | 多维数组（列主序、1-based）；`f2c::array` 是 `arr`（`static_assert` 钉死） |
| `array_intrinsics.h` / `array_intrinsics_v2.h` | `SIZE`/`SHAPE`/`LBOUND`/… 以及 **`MATMUL`/`TRANSPOSE`** |
| `common_manager.h` | COMMON block 内存 |
| `unit_manager.h` | I/O unit 管理 |
| `write.h` / `io.h` / `stop.h` / `namelist.h` | I/O 语句实现 |
| `f2c_data.h` / `f2c_implied_do.h` | DATA / implied-DO 支持 |
| `f2c_readability.h` / `f2c_call_helpers.h` | `f2c::do_trip` / `do_add` / `alias` / `clamp_ext`、`f2c::abi_call` / `call_char_ret` / `call_arr_ret` |
| `f2c_scalar_ptr.h` / `f2c_ptr_array.h` / `fortran_descriptor.h` | 指针/描述符 |
| `abi_mangle.h` | 见上 |

---

## 6. MATMUL：为什么语料**不**链 BLAS

`src/runtime/array_intrinsics_v2.h:174-206`：

- BLAS 是**可选**链接依赖；`f2c::matmul` 下的东西除非被调用否则不 ODR-use；
  **实测**：NASTRAN 与 LAPACK **零** matmul/transpose 调用，MYSTRAN **九**个。
- `#if defined(F2C_NO_BLAS)` → `F2C_HAS_CBLAS 0`，每个元素类型走**便携内核**；
  否则声明 CBLAS 的 `cblas_{s,d,c,z}gemm` 原型（`extern "C"`）。

**三个语料的 config 都带 `-DF2C_NO_BLAS`**，走便携内核。
理由（`AGENTS.md` "MATMUL"）：MYSTRAN 485 case 同树只改这一 flag：

| 配置 | 结果 | CPU 时间 |
|---|---|---|
| OpenBLAS（threaded） | **FAIL — 23 DIFF** | **358.7s** |
| 便携内核 | **PASS — 485/485** | **52.8s** |

DIFF 的一个原因已定位为 **FMA**（`PRESCOTT`(SSE2) → PASS，`HASWELL`(FMA) → FAIL）；
第三个原因仍未解释（`NAS S30 3 digit exponent 1`）。

**结论**：MATMUL 本身是对的且在树内；**不能**把**外部 BLAS** 放到语料的链接行上。

---

## 7. 内建映射表

`src/intrinsics.py`：

- `FORTRAN_INTRINSIC_TO_C`（`:92+`）—— Fortran 内建名 → C++ 运行时名（含 I/O）。
- `ARRAY_VALUED_INTRINSICS`（`:14-23`）—— 结果为**数组**的内建
  （`MATMUL`/`TRANSPOSE`/`RESHAPE`/`CSHIFT`/`EOSHIFT`/`PACK`/`UNPACK`/`SHAPE`）。
  键是**大写 Fortran 名**（铁律 6c：键 Fortran 名，不键解析后的 C++ 名）。
- `ELEMENTAL_ARRAY_DIRECT` / `ELEMENTAL_ARRAY_IMPLIED_DO` —— 元素内建的两条路径。
- `runtime_name(fortran_name, int_width, real_width)` —— 返回 C++ 运行时函数名。

**规则**：缺内建 → 加进表，**绝不**在生成器里硬编码（`docs/reference/codegen.md:321`）。

---

## 8. 常见运算符映射（`docs/reference/codegen.md:299-315`）

| Fortran | C++ |
|---|---|
| `+ - * /` | 同 |
| `**`（real） | `f2c::pow(a,b)` |
| `**`（int） | `f2c::ipow(a,b)` |
| `.EQ.` / `==` | `==`（余此类推） |
| `.AND.` / `.OR.` / `.NOT.` | `&&` / `\|\|` / `!` |
| `//`（拼接） | `f2c::concat(a,b)` |
| `S(I:J)` | `s.substring(i,j)` |
| `S(I:J) = 'hi'` | `s.substring_assign(i,j,"hi")` |

---

## 9. 格式检测与 SKIP 判据

- `.f90/.f95/.f03/.f08` → free-format；`.f/.for/.f77` → fixed（72 列，col 6 续行）。
- SKIP 判据（`docs/reference/compatibility.md:98-105`）：交互式 I/O、非确定输出（date/time/RNG）、
  C++ 整型上与 Fortran 不同、两个编译器都编不了。

---

## 10. 编译 flag（**设计约束，不是旋钮**，`AGENTS.md` §7）

- 测试套件与语料都用 **`-fno-strict-aliasing`**（`void*` ABI 靠 type-punning）。
- **`-falign-functions=64`** 是**固定策略**（见 [`../performance.md`](../performance.md) §3）。
- **`-fno-tree-loop-distribute-patterns`**：g++ 会把运行时界的零循环分配成 memset；
  保持 e2e C++ 与 NASTRAN release 同 flag。
- 语料 config 的 `policy_flags` **排在强制 flag 之前**（last-wins），
  所以语料**无法**覆盖生成码必需的东西（`src/../scripts_v2/protocol_variant.py:327-332`）。

---

## 11. 跨文件模块元数据（`.f2cmod`）

`src/abi/f2cmod.py` 在转译阶段写出并消费 `.f2cmod` 模块接口摘要（通过 `--mod-dir` 指定或自动管理），使消费模块在分离编译或按依赖层并行转译时无需重复加载完整上游源码/IR 即可解析过程签名、接口与派生类型布局。
