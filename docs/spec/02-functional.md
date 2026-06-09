# DeepF2C — 功能需求

## 1. 语言支持

### 1.1 Fortran 标准

| 标准 | 支持级别 | 文件后缀 |
|------|---------|---------|
| FORTRAN 77 (F77) | 完整支持 | `.f` `.for` `.f77` |
| Fortran 90 (F90) | 部分支持：自由格式、模块单元识别、部分声明/数组/I/O 构造 | `.f90` `.f95` `.f03` `.f08` |

> 当前实现说明：词法层覆盖 F77 固定格式和 F90 自由格式；解析/生成层以 F77 常用语法和 F90 常用扩展为主。MODULE、派生类型、INTERFACE、泛型 OPERATOR 等在词法/AST 中有入口或节点，但当前生成器尚未完整实现 C++ 等效代码。

### 1.2 扩展语法支持

| 扩展 | 说明 | C++ 等效 |
|------|------|---------|
| Cray Pointer | `POINTER (p, v)` 内存地址引用 | 原始指针 `T*` + `reinterpret_cast` |
| `!DEC$` / `!DIR$` 指令 | 编译器指令（向量化、对齐） | 转为 C++ pragma 或注释 |
| `IMPLICIT NONE` | 严格变量声明 | 无隐式声明，报错未声明变量 |
| `INCLUDE` | 文件包含 | `#include`（展开后转换） |
| `DATA` 语句 | 静态数据初始化 | 合并到声明中：`f2c_real rv[8] = {0.49, 0.51, ...};`，支持数组和标量 |
| `COMMON` 块 | 全局共享内存 | 全局 `extern "C"` 结构体 + `CommonRegistry` 运行时 |
| `EQUIVALENCE` | 内存别名映射 | `union` |
| `ENTRY` | 多入口点 | 拆分为独立函数 + `static` 局部变量 |
| `SAVE` | 静态变量保留 | `static` 变量 |
| 隐含 DO 循环 | `(expr, i=1,n)` 在 I/O 中 | 展开为 `for` 循环 |
| `WHERE` 构造 | 掩码数组赋值 | 展开为 if 条件 + 循环 |
| `FORALL` 构造 | 并行数组赋值 | 展开为嵌套 for 循环 |
| `ALLOCATABLE` | 动态数组 | `f2c_arrNd<T>` 描述符 + `allocate()`/`deallocate()` |
| 字符子串 | `var(start:end)` 或 `arr(i,j)(start:end)` | `SubstringRef` AST 节点 → `f2c_string<N>::operator()` |
| 内部 WRITE | `write(char_var, fmt) items` | `f2c::sprintf(buf, fmt), items;` 构建器（runtime 格式化+空格填充） |
| 多维数组 | `real a(2,3)` | C++ 多维 `a[2][3]`，保持维度分离 |
| 语句标签 | `10 write(...)` 前导数字标签 | `label_10:` 生成，`GOTO 10`→`goto label_10;` |
| `ERR=` 分支 | `write(10, fmt, err=20)` | 检测 write 返回值，失败时 `goto label_20` |
| `OPEN` 命名参数 | `open(10, file='f.txt', status='old')` | 正确识别 KEYWORD 类型的 `FILE=`/`STATUS=` 等 |

## 2. 核心转换功能

### 2.0 隐式变量处理

> **设计决策**：Fortran 默认按首字母确定变量类型（I-N→INTEGER，其他→REAL）。转换时不会在文件级全局声明隐式变量，而是在**各函数内按需声明为局部变量**，避免不必要的跨函数副作用。

| 场景 | 处理方式 |
|------|---------|
| 子程序内使用了未声明的变量 | 扫描函数体，收集未声明变量，按首字母推断类型，声明在函数顶部 |
| 多个子程序使用同名隐式变量 | 各自独立声明，互不干扰 |
| `IMPLICIT NONE` | 无隐式声明，未声明变量报错 |

### 2.1 函数转换 — `void*` 接口策略

> **核心设计决策**：Fortran 的类型系统在调用时不做严格检查，调用方和被调用方可能用不同类型解释同一块内存。为防止 C++ 编译失败，**所有函数参数统一使用 `void*`**。

#### 2.1.1 设计原理

```
Fortran 调用:                     C++ 转换后:

call foo(a, b)                    foo_(&a, &b);
                                  // a,b 是任意类型的指针，都转成 void*
                                  // C++ 编译器不检查 void* 的类型匹配

subroutine foo(aa, bb)            void foo_(void* aa_ptr, void* bb_ptr) {
  real aa, bb                       float& aa = *static_cast<float*>(aa_ptr);
  ! do something                    float& bb = *static_cast<float*>(bb_ptr);
end                                 // do something
                                  }
```

#### 2.1.2 类型不匹配的处理

| 场景 | Fortran 行为 | `void*` 策略 |
|------|-------------|-------------|
| 调用方传 INTEGER，被调用方声明 REAL | 编译通过，按位重解释 | 调用方传 `&int_val`，被调用方 `static_cast<float*>` 重解释 |
| 调用方传 REAL，被调用方声明 INTEGER | 同上 | 同理 |
| 调用方传 INTEGER*4，被调用方声明 INTEGER*8 | 读 8 字节但只提供了 4 字节 | 被调用方以声明类型为准读取，编译器不报错 |

#### 2.1.3 转换规则

| Fortran | 当前 C++ 接口 | 函数体内部 |
|---------|----------------------|-----------|
| `SUBROUTINE sub(a,b)` | 头文件声明 `void SUB(void* _p_a, void* _p_b)`；非 Windows 平台 `#define SUB sub_` | `f2c_real& a = *static_cast<f2c_real*>(_p_a);` |
| `FUNCTION f(x)` | 头文件声明 `void F(void* _result, void* _p_x)`；返回值通过隐藏结果指针传回 | 返回值也通过 void* 传回 |
| 字符串参数 | `void* msg, f2c_integer len_msg` | `f2c::f2c_string<N>& s = *static_cast<f2c::f2c_string<N>*>(msg);` |
| 数组参数 | `void* arr` | `float* farr = static_cast<float*>(arr);` |
| `OPTIONAL` 参数 | `void* x` | `if (x != nullptr) { ... }` |

> **跨平台符号名**：当前生成器在 `.h` 中声明大写过程名，并在非 Windows 平台生成 `#define UPPER lower_`；Windows 平台保持 `#define UPPER UPPER`。

#### 2.1.4 示例

```fortran
! 调用方：传入 INTEGER（但被调用方声明为 REAL）
program main
  integer a, b
  a = 1065353216    ! IEEE 754 中 1.0f 的 bit 表示
  b = 1073741824    ! IEEE 754 中 2.0f 的 bit 表示
  call foo(a, b)
end

subroutine foo(aa, bb)
  real aa, bb
  write(6, *) aa + bb
end
```

```cpp
// 转换后的 C++
extern "C" void foo_(void* aa_ptr, void* bb_ptr) {
    // 被调用方按 REAL (float) 解释参数
    float& aa = *static_cast<float*>(aa_ptr);
    float& bb = *static_cast<float*>(bb_ptr);
    printf("%g\n", aa + bb);   // 输出 3.0
}

int main() {
    int32_t a = 1065353216;    // 1.0f 的 bit 表示
    int32_t b = 1073741824;    // 2.0f 的 bit 表示
    foo_(&a, &b);              // 调用方传 int32_t*, 被调用方当 float* 用
    return 0;
}
```

### 2.2 参数传递与 ABI 等效

| Fortran 语义 | C++ 转换（void* 策略） | 说明 |
|-------------|----------------------|------|
| 引用传递（默认） | `void*` 指针 | Fortran 默认按引用传递，void* 保留 ABI |
| `VALUE` 属性 | 值参数（非 void*） | 少数使用 VALUE 的情况 |
| 数组参数 | `void*` + 维度信息 | 保持列主序内存布局 |
| 假定大小数组 `(*)` | `void*` + 显式长度参数 | 额外传递尺寸 |
| `OPTIONAL` 参数 | `void*` + NULL 哨兵 | 缺失时传 `nullptr` |
| 字符串参数 | `void*` + 隐藏长度参数 | Fortran 在末尾附加 `int` 长度 |
| `COMPLEX` 类型 | `void*` → 内部 `reinterpret_cast` | 确保内存布局一致 |

### 2.3 类型映射

> **关键设计**：Fortran 类型宽度可通过编译参数控制。生成的 C++ 使用 `f2c_*` typedef 别名；当前实现通过生成端写入 `F2C_INTEGER_IS_I8` / `F2C_REAL_IS_DOUBLE` 宏，并由 `runtime/common.h` 调整类型别名以匹配原始 Fortran 的编译选项。

| Fortran | C++ typedef | 默认宽度 | 说明 |
|---------|-----------|---------|------|
| `INTEGER` / `INTEGER*4` | `f2c_integer` | 4 (`int32_t`) | 可用 `-fdefault-integer-8` 或 `-i8` 改为 8 |
| `INTEGER*2` | `f2c_i2` | 2 (`int16_t`) | |
| `INTEGER*8` | `f2c_i8` | 8 (`int64_t`) | |
| `REAL` / `REAL*4` | `f2c_real` | 4 (`float`) | 可用 `-fdefault-real-8` 或 `-r8` 改为 8 |
| `REAL*8` / `DOUBLE PRECISION` | `f2c_double` | 8 (`double`) | |
| `COMPLEX` / `COMPLEX*8` | `f2c_complex` | 8 (`struct {f2c_real r,i;}`) | |
| `COMPLEX*16` | `f2c_dcomplex` | 16 (`struct {f2c_double r,i;}`) | |
| `LOGICAL` | `f2c_logical` | 4（struct `{int32_t val;}`） | **独立结构体**，模板可区分于 INTEGER，输出 T/F |
| `CHARACTER` | `char` | 1 | |

### 2.3.1 配置 Fortran 编译参数

```cpp
// runtime/common.h — 根据生成端宏匹配原始 Fortran 的编译参数

// 如果 Fortran 用 ifort -r8 编译，生成端定义：
// #define F2C_REAL_IS_DOUBLE

// 如果 Fortran 用 gfortran -fdefault-integer-8 编译，生成端定义：
// #define F2C_INTEGER_IS_I8

// 如果 Fortran 用 gfortran -fdefault-real-8 编译，生成端定义：
// #define F2C_REAL_IS_DOUBLE
```

### 2.4 控制流

| Fortran | C++ |
|---------|-----|
| `IF ... ELSE IF ... ELSE ... ENDIF` | `if ... else if ... else ...` |
| `DO i=1,n ... ENDDO` | `for (int i=1; i<=n; ++i)` |
| `DO WHILE (cond) ... ENDDO` | `while (cond)` |
| `SELECT CASE (n)` | `switch (n)` |
| `GOTO 100` | `goto label_100;` |
| `CYCLE` / `EXIT` | `continue` / `break` |
| `STOP 'msg'` | `fprintf(stderr,"msg\n"); exit(0);` |
| `ARITHMETIC IF` | `if-else` 链 |
| 计算 GOTO | `switch` |
| 交替返回 `*` | `int*` 标签 + `switch` |

### 2.5 数组 — C++ 运行时辅助类

> **设计决策**：Fortran 数组语义远超 C 原生数组——假定形状 (`:`)、可分配 (`ALLOCATABLE`)、切片三元组 `(start:end:stride)`、向量下标、整体运算、WHERE/FORALL 等。单纯用 `F2C_IDX2` 宏无法处理切片、形状未知的哑参数、动态分配等场景。因此提供**数组描述符运行时类**。

#### 2.5.1 数组描述符设计

按秩（rank）模板化，秩在编译时已知（代码生成器从 Fortran 声明获取）：

```cpp
// 1D 数组描述符
template<typename T>
struct f2c_arr1d {
    T* data;                // 数据指针
    f2c_integer extent;     // 元素数量
    f2c_integer lbound;     // 下界（默认 1）
    f2c_integer stride;     // 步长（默认 1，切片时非 1）
    bool owns;              // 是否拥有内存（ALLOCATABLE）

    T& at(f2c_integer i);                     // a(i)
    f2c_arr1d<T> slice(i1, i2, step=1);      // a(i1:i2:step)
    void allocate(f2c_integer n);             // ALLOCATE
    void deallocate();                        // DEALLOCATE
    f2c_integer size() const;                 // SIZE()
};

// 2D 数组描述符
template<typename T>
struct f2c_arr2d {
    T* data;
    f2c_integer ext1, ext2;     // 各维度元素数
    f2c_integer lb1, lb2;       // 各维度下界
    f2c_integer s1, s2;         // 各维度步长（列主序）
    bool owns;

    T& at(f2c_integer i, f2c_integer j);
    f2c_arr1d<T> slice_row(f2c_integer i);       // a(i, :)
    f2c_arr1d<T> slice_col(f2c_integer j);       // a(:, j)
    f2c_arr2d<T> slice_rows(f2c_integer i1, f2c_integer i2);
    void allocate(f2c_integer n1, f2c_integer n2);
    void deallocate();
    f2c_integer size(f2c_integer dim) const;
};
```

#### 2.5.2 关键场景对照

| Fortran | C++ 运行时 | 说明 |
|---------|-----------|------|
| `real :: a(10)` | `f2c_real a[10];` | 显式形状：纯栈分配，无需描述符 |
| `real, allocatable :: a(:)` | `f2c_arr1d<f2c_real> a;` | 可分配：描述符 + owns=true |
| `subroutine s(a)` 含 `real :: a(:)` | `void s_(f2c_arr1d<f2c_real>& a)` | 假定形状：描述符由调用方传入 |
| `a(2:8:3)` | `a.slice(2, 8, 3)` | 切片：返回 stride≠1 的视图 |
| `a(:, 3)` | `a.slice_col(3)` | 列切片：1D 视图 |
| `allocate(a(10,20))` | `a.allocate(10, 20)` | 动态分配 |
| `size(a)`, `size(a, 2)` | `a.size()`, `a.size(2)` | 形状查询 |
| `a + b`（整体运算） | `a + b`（运算符重载） | 返回新数组，零手写循环 |
| `a * 2.0`（标量广播） | `a * 2.0f`（运算符重载） | 标量广播到每个元素 |
| `a > b`（逐元素比较） | `a > b` → `f2c_arr1d<f2c_logical>` | 返回逻辑掩码数组 |
| `a += b`（原地更新） | `a += b`（复合赋值运算符） | 修改左操作数 |

#### 2.5.3 代码生成策略

| 场景 | 生成方案 |
|------|---------|
| 简单显式形状数组 + 普通下标 `a(i,j)` | 内联 `F2C_IDX2` 宏，零开销 |
| 假定形状哑参数 | 使用 `f2c_arrNd<T>` 描述符引用 |
| ALLOCATABLE 局部变量 | 声明 `f2c_arrNd<T>` 并调用 `allocate()` |
| 切片作为实参传递 `call sub(a(1:5:2))` | 创建临时视图 `a.slice(1,5,2)` |
| 数组构造器 `(/1,2,3/)` | 生成 `f2c_arr1d<T>` 并用初始化列表赋值 |
| WHERE / FORALL | 代码生成显式循环 + if 条件 |
| 数组整体运算 `a+b`, `a-b`, `a*b`, `a/b` | `a + b` 等运算符重载，返回新拥有数组 |
| 数组比较 `a > b`, `a == b` 等 | `a > b` → `f2c_arrNd<f2c_logical>`，返回逻辑掩码 |
| 数组标量广播 `a + 2.0` | `a + 2.0f` 运算符重载 |
| 数组原地更新 `a = a + b` | `a += b` 复合赋值（避免临时数组） |

#### 2.5.4 字符串数组与字符类型

**字符类型分层策略**：

| Fortran 类型 | C++ 类型 | 说明 |
|-------------|---------|------|
| `CHARACTER*1` | `char` | 单字符：直接使用 C `char`，与 C 标准库兼容 |
| `CHARACTER*N`（N>1） | `f2c::f2c_string<N>` | 多字符：使用运行时模板类，支持 LEN/TRIM/INDEX 等内建函数 |
| `CHARACTER*N :: arr(M)` | `f2c::f2c_string<N> arr[M]` | 字符串数组 |

> **设计原因**：`CHARACTER*1` 用 `char` 可避免 `vfprintf("%s", char_val)` 的段错误；多字符用 `f2c_string<N>` 可复用字符串内建函数（INDEX、LNBLNK 等）。

`character(len=10) :: strs(5)` → `f2c_arr1d<f2c_string<10>> strs;`

#### 2.5.5 数组内建函数（运行时库）

以下内建函数实现为 `array_intrinsics.h` 中的模板函数：

| 函数 | 运行时 API | 说明 |
|------|-----------|------|
| `SUM(array)` | `f2c::sum(arr)` | 归约求和 |
| `PRODUCT(array)` | `f2c::product(arr)` | 归约求积 |
| `MAXVAL(array)` | `f2c::maxval(arr)` | 最大值 |
| `MINVAL(array)` | `f2c::minval(arr)` | 最小值 |
| `MAXLOC(array)` | `f2c::maxloc(arr)` | 最大值位置（返回 1 基索引） |
| `MINLOC(array)` | `f2c::minloc(arr)` | 最小值位置 |
| `SIZE(array [, dim])` | `arr.size()` 或 `arr.size(dim)` | 数组大小 |
| `DOT_PRODUCT(a, b)` | `f2c::dot_product(a, b)` | 向量点积 |
| `MATMUL(a, b)` | `f2c::matmul(a, b)` → `f2c_arr2d<T>` | 矩阵乘法 |
| `TRANSPOSE(a)` | `f2c::transpose(a)` | 转置 |
| `ANY(mask)` | `f2c::any(mask)` | 逻辑或归约 |
| `ALL(mask)` | `f2c::all(mask)` | 逻辑与归约 |
| `COUNT(mask)` | `f2c::count(mask)` | 真值计数 |
| `CSHIFT(arr, shift)` | `f2c::cshift(arr, shift)` | 循环平移 |
| `EOSHIFT(arr, shift)` | `f2c::eoshift(arr, shift)` | 末端平移 |
| `PACK(arr, mask)` | `f2c::pack(arr, mask)` | 按掩码打包 |
| `UNPACK(vec, mask, field)` | `f2c::unpack(vec, mask, field)` | 按掩码解包 |
| `RESHAPE(arr, shape)` | `f2c::reshape(arr, d1, d2)` | 重塑形状 |
| `LBOUND(arr [, dim])` | `arr.lbound()` / `arr.lbound(dim)` | 下界 |
| `UBOUND(arr [, dim])` | `arr.ubound()` / `arr.ubound(dim)` | 上界 |

### 2.6 I/O 转换 — C++ 运行时辅助库

> **设计决策**：Fortran 的 I/O 语义复杂（格式化字符串、文件号管理、ERR/END 分支），直接转换为 printf/scanf 过于脆弱。采用**C++ 运行时辅助库**方案：转换后的 C++ 代码链接到 `deepf2c/runtime/` 中的辅助类和函数。

#### 2.6.1 运行时库结构

```
deepf2c/runtime/          # 12 个头文件，统一入口 common.h
├── common.h              # f2c_* typedef、F2C_API/F2C_IDX/F2C_FMT 宏、标准头
├── intrinsics.h          # 标量内建函数（60+）：SIGN/DIM/NINT/ABS/MAX/MIN/三角函数/类型转换
├── array.h               # 数组描述符 1D/2D/3D（切片、ALLOCATE、运算符重载、逻辑掩码）
├── array_intrinsics.h    # 数组内建函数（17 个）：SUM/MATMUL/TRANSPOSE/PACK/CSHIFT/RESHAPE...
├── unit_manager.h        # 文件号全局单例（OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE）
├── write.h               # FORMAT→printf 转换 + write builder（逗号运算符链式输出）
├── io.h                  # OPEN/CLOSE/READ/INQUIRE 等链式 builder API
├── common_manager.h      # COMMON 块注册表（declare/link/get/BLOCK DATA 初始化）
├── f2c_data.h            # DATA 一次性初始化包装器 data_var/data_arr
├── f2c_implied_do.h      # I/O 隐含 DO 的 f2c::ido() 表达式包装器
├── fortran_string.h      # f2c_string<N> 模板类 + INDEX/LNBLNK/ICHAR/CHAR/ADJUSTL 等
└── stop.h                # STOP/ERROR STOP/PAUSE
```

生成的 C++ 代码包含 `#include "runtime/common.h"`，S6 会把 `deepf2c/runtime/` 复制到输出目录下的 `runtime/`，`common.h` 再级联包含其他运行时头文件。

#### 2.6.2 unit_manager — 文件号管理器

Fortran 用整数（unit=6）引用文件。`f2c::UnitManager` 是全局单例，管理 unit→FILE* 映射：

```cpp
f2c::units().init_defaults();                    // 5→stdin, 6→stdout, 0→stderr
f2c::units().open_unit(10, "f.txt", ...);        // OPEN
f2c::units().close_unit(10);                     // CLOSE
f2c::units().get_fp(6);                          // 获取 stdout
f2c::units().rewind_unit(10);                    // REWIND
```

#### 2.6.3 write.h — WRITE 辅助与 FORMAT 转换

##### FORMAT→printf 转换规则

`fortran_format_to_printf()` 将 Fortran FORMAT 字符串转换为 C printf 格式：

| Fortran FORMAT | printf 格式 | 说明 |
|---------------|-----------|------|
| `(I5)` | `%5d` | 整数 |
| `(F4.1)` | `%4.1f` | 浮点 |
| `(F4.1,1X,I2)` | `%4.1f %2d\n` | 组合格式，`1X`→空格 |
| `(8I3)` | `%3d`（重复8次） | 重复计数 + 隐含 DO |
| `(A)` | `%s`（字符串）/ `%c`（单字符） | 字符输出 |
| `(E12.4)` | `%12.4e` | 科学计数 |
| `(D23.10)` | `%23.10e` | 双精度科学计数 |
| `(L1)` | `%d` | 逻辑值 |
| `(G12.5)` | `%g` | 通用格式 |

> **修复记录**：repeat 计数初始值从 `1` 改为 `0`（再加 `if (repeat==0) repeat=1`），修复了 `1X` 被误解析为 `repeat=11` 导致格式字符串损坏的 bug。

##### 主 API

```cpp
// 逗号运算符链式输出（推荐，代码更像 Fortran）
f2c::write(6), a, b, c;          // write(6,*) a, b, c → 自动处理连续字符项无空格

// 格式化输出（自动将 Fortran FORMAT → C printf 格式）
f2c::write(6, "(f4.1,1x,i2)"), val, num;

// READ / OPEN / CLOSE 使用同一 builder 风格
f2c::read(10, "(i5)"), num;
f2c::open(10).file("f.txt").status("OLD");
f2c::close(10);

// 底层 API（供回退使用）
f2c::write_default(fp, x);        // 单变量默认格式
f2c::write_default_nospace(fp, c); // 无前导空格的字符输出
f2c::write_end_record(fp);        // 换行
```

> **设计要点**：`write_list::operator,` 内部通过 `if constexpr` 检测类型是否为字符/字符串（`char`/`const char*`/`f2c_string<N>`），连续字符项自动去除前导空格，与 Fortran 语义一致。

#### 2.6.4 WRITE 转换对照

| Fortran | 生成的 C++ |
|---------|-----------|
| `write(6,*) x` | `f2c::write(6), x;` |
| `write(6,*) a, b, c` | `f2c::write(6), a, b, c;` |
| `write(6,*) 'hello', name` | `f2c::write(6), "hello", name;` |
| `write(6,'(f4.1)') val` | `f2c::write(6, "(f4.1)"), val;` |
| `write(6,'(a)') c`（单字符） | `f2c::fprint(6, "%c\n", c);` — 避免 `%s`+`char` 段错误 |
| `write(6,'(8i3)') (nint(rv(i)),i=1,8)` | `f2c::write(6, "(8i3)"), f2c::ido(1, 8, [&](f2c_integer i){ ... });` |
| `print *, x` | `f2c::write(6), x;` |
| `read(10,'(i5)') n` | `f2c::read(10, "(i5)"), n;` |
| `open(10, file='f.txt')` | `f2c::open(10).file("f.txt");` |
| `close(10)` | `f2c::close(10);` |
| `rewind(10)` | `f2c::rewind(10);` |

##### 内部 WRITE（字符变量作 unit）

**简单内部 WRITE**（新 `sprintf` 构建器，runtime 负责格式化）：
```fortran
! Fortran — 格式化输出写入字符变量
write(buf, '(i3)') num
```
```cpp
// C++ — f2c::sprintf 构建器，析构时自动空格填充到目标 f2c_string
f2c::sprintf(buf, "(i3)"), num;
```

**子串内部 WRITE**（仍用 temp buffer，逐字符拷贝）：
```fortran
character buf(2,3)*4
write(buf(i,j)(2:3), '(i1,a1)') i, '*'
```
```cpp
// C++ — sprintf 到临时缓冲区，再逐字符拷贝到子串
char _f2c_tmp[256];
snprintf(_f2c_tmp, sizeof(_f2c_tmp), "%1d%1c", i, '*');
for (f2c_integer _k = 2, __j = 0; _k <= 3; _k++, __j++) {
    buf[(i-1)][(j-1)](_k) = _f2c_tmp[__j];
}
```

##### 字符子串

Fortran 的 `s(2:3)` 和数组元素的 `buf(i,j)(2:3)` 解析为 `SubstringRef` AST 节点，生成器展开为 `f2c_string<N>::operator()(pos)` 逐字符调用。

##### 列表定向格式可配置

| 标志 | 宏覆盖 | 效果 |
|------|--------|------|
| 默认 | `F2C_FMT_INTEGER="%12d"`, `F2C_FMT_REAL="%13.8f"` | gfortran 默认格式 |
| `--int8` | `F2C_FMT_INTEGER="%21d"` | 匹配 `-fdefault-integer-8` |
| `--real8` | `F2C_FMT_REAL="%21.16f"` | 匹配 `-fdefault-real-8` |

##### 隐含 DO 循环

Fortran 的 `(expr, i=1,n)` 隐含 DO 在 I/O 列表中展开为显式 C++ `for` 循环：

```fortran
! Fortran
write(6, '(8i3)') (nint(rv(i)), i=1,8)
```
```cpp
// C++ — 格式字符串去外层括号后提取内层格式
for (f2c_integer i = 1; i <= 8; i++) {
    fprintf(fp, "%3d", f2c_nint(rv[(i - 1)]));
}
fprintf(fp, "\n");
```

##### 单字符 `(a)` 格式

当 `(a)` 格式的参数是 `char`（非 `f2c_string<N>`），改用 `%c` 直接输出，避免 `%s` 将 char 值误当作指针导致的段错误。

#### 2.6.5 common_manager.h — COMMON 块运行时支持

> **设计动机**：COMMON 块是 Fortran 的全局共享内存机制。多个文件声明同名 COMMON 块时，它们共享同一块物理内存。在混合 Fortran/C++ 场景中，C++ 代码需要访问未转换 Fortran 文件中的 COMMON 块，反之亦然。运行时管理器提供统一的 COMMON 块注册和访问接口。

##### 核心概念

```cpp
// ── 声明 COMMON 块结构体（由代码生成器生成） ──
struct f2c_common_foobar {
    f2c_integer n;
    f2c_real    x;
    f2c_real    y;
};

// ── 注册：告诉运行时"这个 COMMON 块由 C++ 管理" ──
f2c::common_registry::declare<f2c_common_foobar>("foobar");

// ── 链接：告诉运行时"这个 COMMON 块由 Fortran 管理" ──
extern "C" { extern f2c_common_foobar foobar_; }  // Fortran 符号
f2c::common_registry::link("foobar", &foobar_);

// ── 访问：获取指定 COMMON 块的成员 ──
auto& cb = f2c::common_registry::get<f2c_common_foobar>("foobar");
cb.n = 42;
```

##### 功能对照

| 场景 | 方案 |
|------|------|
| 全部文件都转换为 C++ | 代码生成器直接生成 `extern struct` 声明，无需运行时注册 |
| 部分文件保留 Fortran | 转换后的 .cpp 通过 `common_registry::link()` 关联 Fortran 符号 |
| BLOCK DATA 初始化 | `common_registry::init_blockdata()` 在 main() 前完成初始化 |
| 无名 COMMON（blank common） | 使用特殊名 `""` 或 `"$BLANK"` 注册 |
| SAVE 语义 | 运行时保证 COMMON 块在程序生命周期内不被释放 |

#### 2.6.6 fortran_string.h — Fortran 字符串运行时

> **设计动机**：Fortran `CHARACTER` 类型与 C 字符串差异巨大：Fortran 字符串是定长的、空格右填充的、通过隐藏长度参数传递的。直接用 `char*` 会丢失长度信息，导致 `LEN`、`TRIM`、子串操作等无法正确实现。

##### 核心类型

```cpp
template<size_t N>
class f2c_string {
    char data_[N];
public:
    f2c_string();                          // 空格填充初始化
    f2c_string(const char* s);              // C 字符串→Fortran 字符串（补空格）
    
    size_t len() const;                     // LEN() — 声明长度
    size_t len_trim() const;                // LEN_TRIM() — 去除尾部空格的长度
    f2c_string<N> trim() const;             // TRIM()
    
    // 子串 s(i:j)
    std::string substr(int i, int j) const; // 1基索引
    
    // 拼接 //
    template<size_t M>
    f2c_string<N+M> operator+(const f2c_string<M>& other) const;
    
    // 比较（按 Fortran 字典序，LLT/LLE/LGT/LGE）
    bool operator<(const f2c_string<N>& other) const;
    
    operator const char*() const;           // 隐式转 C 字符串（用于 %s）
};
```

##### 隐藏长度参数

Fortran 字符串在参数传递时，编译器在末尾追加一个隐藏的 `int` 长度参数。C++ 端需要模拟此行为：

```fortran
! Fortran
subroutine foo(c)
  character(len=10) :: c
end
```
```cpp
// C++ — void* 接口 + 隐藏长度
extern "C" void foo_(void* c_ptr, f2c_integer c_len) {
    auto& c = *static_cast<f2c_string<10>*>(c_ptr);
    // c 已包含 10 字符空间
}
```

#### 2.6.7 stop.h — STOP / PAUSE 处理

> Fortran 的 STOP 和 PAUSE 语义与 C 的 exit/abort 不同：STOP 会打印消息和退出码，PAUSE 支持交互式继续。运行时提供统一封装。

```cpp
namespace f2c {
    // STOP 'msg' 或 STOP n
    [[noreturn]] inline void fortran_stop(const char* msg = nullptr, int code = 0);
    
    // ERROR STOP 'msg' (F2008)
    [[noreturn]] inline void fortran_error_stop(const char* msg = nullptr, int code = 1);
    
    // PAUSE 'msg' — 交互式暂停，等待用户按 Enter 继续
    inline void fortran_pause(const char* msg = nullptr);
}
```

#### 2.6.8 intrinsics.h — 内建函数运行时库

> Fortran 内建函数（INTRINSIC）有一大部分无法 1:1 映射到 C 标准库，需要运行时封装。以下从 `common.h` 中独立出来，成为 `intrinsics.h`。

##### 已实现/已映射

| Fortran 内建 | C++ 运行时 | 说明 |
|-------------|-----------|------|
| `SIGN(a,b)` | `f2c_sign_real/int/double(a,b)` | 符号传递 |
| `DIM(a,b)` | `f2c_dim_real/int/double(a,b)` | 正差值 max(a-b,0) |
| `MOD(a,b)` | `f2c_mod_int(a,b)` | 取模 |
| `NINT(x)` | `f2c_nint(x)` | 最近整数 |
| `ABS(x)` | `f2c_abs_*(x)` | 绝对值（按类型） |
| `MAX/MIN` 及 F77 变体 | `std::max` / `std::min` | 多实参时生成 initializer-list 形式 |
| `DBLE/FLOAT/REAL/INT/IFIX/IDINT` | `static_cast<...>` | 类型转换 |
| `CMPLX/DCMPLX/CONJG/AIMAG` | `f2c_*` 复数辅助 | 复数构造、共轭、虚部 |
| `INDEX/ICHAR/CHAR/LNBLNK` | `f2c::f2c_*` / `static_cast<char>` | 字符串/字符辅助 |
| `LGE/LGT/LLE/LLT` | `f2c_l*` | 字符串字典序比较 |
| `SQRT/SIN/COS/TAN/EXP/LOG/LOG10` 及 D 前缀 | `std::` 数学函数 | C++ 标准库映射 |

##### 仍需补齐或验证

| Fortran 内建 | 当前状态 |
|-------------|----------|
| `AINT(x)`, `ANINT(x)` | 运行时/映射表未完整覆盖 |
| `SCAN(s,set)` | 文档目标存在，当前映射表未覆盖 |
| 数组内建带 `DIM`/`MASK` 的完整语义 | 运行时有基础模板，代码生成覆盖需按测试继续补齐 |

### 2.7 MODULE 支持

| Fortran 90 | C++ |
|-----------|-----|
| `MODULE mod ... END MODULE` | `namespace mod { ... }` |
| `USE mod` | `using namespace mod;` |
| `USE mod, ONLY: a` | `using mod::a;` |
| `PUBLIC` / `PRIVATE` | `public:` / `private:` |
| `INTERFACE` 块 | 函数声明 |
| `INTERFACE OPERATOR(+)` | `T operator+(...)` |
| `CONTAINS` | 内部函数定义 |

> 当前代码状态：`MODULE` AST 节点和相关关键字已存在，完整模块命名、`USE ONLY` 符号导入、接口块和模块过程代码生成仍属于后续完善范围。

## 3. 测试驱动功能需求（`test/*.f`）

### 3.1 扫描范围与排除规则

本节来自 2026-06-09 对项目根目录 `test/` 下所有小写 `.f` 测试源码的扫描，作为后续开发的需求基线。

| 项目 | 数量 / 规则 |
|------|-------------|
| `.f` 测试文件总数 | 586 |
| 黑名单来源 | `run_blacklist.json` 的 `gfortran`、`convert`、`build`、`diff` 全部分类合并 |
| 被排除 `.f` 文件 | 78 |
| 纳入需求分析 `.f` 文件 | 508 |
| 匹配方式 | 根目录单文件按文件 stem 匹配；子目录多文件案例按测试目录名或文件 stem 匹配 |

### 3.2 程序单元与过程调用

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| 主程序 `PROGRAM` / 隐式主程序 | 约 499 个文件 | 生成 `int main(int argc, char** argv)`；在 `main` 开头完成局部声明、DATA 初始化和运行时初始化；结尾返回 0 |
| `SUBROUTINE` | 约 167 个文件 | 生成 `extern "C"` ABI 函数；公开符号使用当前大写声明 + 平台 `#define` 策略；形参统一接收 `void*` 并在函数体内恢复引用 |
| `FUNCTION` | 约 25 个文件 | 对标量返回值生成隐藏 `_result` 指针参数；函数名赋值或局部结果变量最终写回 `_result` |
| 过程实参 / 外部过程 `EXTERNAL` | 约 15 个文件 | 支持子程序/函数名作为实参传递；生成前向声明或函数指针包装，避免未声明符号导致 C++ 编译失败 |
| 交替返回 `*` | 多个 `alternate_return_*` 用例 | 形参中为每个 `*` 生成返回标签指针；`RETURN n` 设置对应标签并返回；调用方按标签跳转 |
| `ENTRY` 多入口 | 约 10 个文件 | 每个入口生成独立 ABI 函数；共享宿主过程的静态局部状态、DATA 初始化和 SAVE 变量 |
| 内部过程 / `CONTAINS` 近似场景 | 少量测试 | 后续应将内部过程提升为静态辅助函数或 lambda，并保持宿主作用域可访问变量的语义 |

### 3.3 类型、声明与常量

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| `INTEGER`、`INTEGER*n` | 约 209 个文件 | 映射到 `f2c_integer`、`f2c_i2`、`f2c_i8`；受 `--int8` / `F2C_INTEGER_IS_I8` 控制默认宽度 |
| `REAL`、`REAL*n` | 约 91 个文件 | 映射到 `f2c_real`、`f2c_double`；受 `--real8` / `F2C_REAL_IS_DOUBLE` 控制默认宽度 |
| `DOUBLE PRECISION` | 约 29 个文件 | 映射到 `f2c_double`；格式化输出、READ 和数学内建函数必须保持双精度 |
| `COMPLEX`、复数函数 | 约 30 个文件 | 映射到 `f2c_complex` / `f2c_dcomplex`；支持实部/虚部布局、复数参数、复数返回、`CMPLX`、`DCMPLX`、`CONJG`、`AIMAG` 等 |
| `LOGICAL`、逻辑表达式 | 约 28 个文件 | 映射到 `f2c_logical`；支持 `.TRUE.` / `.FALSE.`、逻辑输出、`.AND.` / `.OR.` / `.NOT.` / `.EQV.` / `.NEQV.` |
| `CHARACTER*n` / 字符串 | 约 116 个文件 | `CHARACTER*1` 映射为 `char`；更长定长字符串映射为 `f2c::f2c_string<N>`；按 Fortran 规则右侧空格填充、截断和比较 |
| `PARAMETER` | 约 55 个文件 | 生成 `constexpr` 或 `const` 值；允许用于数组维度、FORMAT、表达式和 DATA 初始化 |
| `IMPLICIT` / `IMPLICIT NONE` | 约 103 个文件 | 默认 I-N 为整数、其他为实数；自定义 `IMPLICIT type(range)` 覆盖首字母规则；`IMPLICIT NONE` 下未声明变量必须诊断 |
| `SAVE` | 约 23 个文件 | 对局部变量生成 `static` 或等效持久存储；与 DATA、ENTRY、多次调用共同保持状态 |
| `DATA` 标量/数组/字符串初始化 | 约 66 个文件 | 静态一次初始化；标量可用 `f2c::data_var<T>`，数组可用初始化列表、`f2c::data_arr<T,N>` 或显式逐元素赋值；不得在每次调用时重复初始化 |

### 3.4 内存布局、COMMON 与别名

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| `COMMON` 命名/无名共享块 | 约 70 个文件 | 同名 COMMON 在同一转换单元内共享存储；跨文件需要生成一致的 `common_blocks.h/cpp` 或运行时注册；空白 COMMON 使用稳定特殊名 |
| `BLOCK DATA` 初始化 COMMON | 约 4 个文件 | 生成独立初始化单元；程序启动或首次访问前完成 COMMON 初始化；多 BLOCK DATA 不得重复覆盖用户运行期写入 |
| `EQUIVALENCE` | 约 34 个文件 | 使用 `union`、字节缓冲区或 typed view 表达重叠存储；必须保持偏移、对齐、数组元素别名和 COMMON 中别名 |
| Cray Pointer `POINTER (p, v)` | 约 11 个文件 | 指针变量保存地址整数或原始指针；pointee 使用 `reinterpret_cast<T*>` 访问；支持与 COMMON、数组、字符 pointee 混用 |
| Hollerith 常量 | 约 15 个文件 | 按原始字节序解释为字符序列、整数或 DATA 初值；不得把 Hollerith 当作普通十进制数字 |
| BOZ/十六进制常量 | 少量测试 | 支持 `B'...'`、`O'...'`、`Z'...'` / `X'...'` 形式，按上下文转换到整数、逻辑或 DATA 字节模式 |

### 3.5 数组、下标、切片与隐含循环

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| 显式数组和多维数组 | 大量测试 | 保持 Fortran 列主序语义；固定形状局部数组可生成 C++ 数组；访问时统一进行 1 基到 0 基转换 |
| 可调数组 / 假定大小 `(*)` | 多个调用测试 | 形参保留指针 ABI；维度来自额外参数或调用约定；访问时使用声明维度计算偏移 |
| 数组元素赋值和数组实参 | 大量测试 | 标量元素按引用传递；数组整体作为首元素地址或描述符传递；标量/数组实参不匹配时仍允许 `void*` ABI |
| 字符子串和数组元素子串 | 约 47 个文件包含 `:` 形式 | `s(i:j)` 生成子串 view 或逐字符访问；`arr(i)(j:k)` 支持数组元素后再取子串 |
| I/O 隐含 DO | 约 55 个文件 | 生成 `f2c::ido(start,end[,step], lambda)` 或显式循环；嵌套隐含 DO 必须按 Fortran 展开顺序输出/读取 |
| 幂运算 `**` | 约 17 个文件 | 映射到 `std::pow`；整数幂、实数幂、复数幂按操作数类型分派 |
| 数组内建和数组操作目标 | 部分测试被黑名单排除但仍作为路线需求 | `SUM`、`PRODUCT`、`MATMUL`、`RESHAPE`、`SIZE` 等应优先使用 `array_intrinsics.h`，并支持 `DIM` / `MASK` 后续扩展 |

### 3.6 控制流与标签

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| 块 IF / 逻辑 IF / ELSEIF / ELSE | 约 98 个文件 | 生成结构化 `if` / `else if` / `else`；单行逻辑 IF 包装成单语句块 |
| 算术 IF | 约 3 个文件 | 对表达式结果生成 `<0`、`==0`、`>0` 三路跳转 |
| `DO` 计数循环 | 约 120 个文件 | 生成 `for` 循环；支持显式步长、负步长和标签终止形式；循环变量更新遵守 Fortran 包含上界规则 |
| `DO WHILE` | 约 4 个文件 | 生成 `while (cond)`；条件表达式按 Fortran 逻辑规则转换 |
| `GOTO` / 标签 | 约 40 个文件 | 前导数字标签生成 `label_N:`；普通 `GOTO N` 生成 `goto label_N;` |
| 计算 GOTO | 少量测试 | 生成 `switch` 或标签表；表达式越界时按 Fortran 语义不跳转 |
| `ASSIGN` / 赋值 GOTO | 约 8 个文件 | 将标签变量建模为整数标签值；赋值 GOTO 按变量值分派到候选标签 |
| `CONTINUE`、`RETURN`、`STOP`、`PAUSE` | 多个测试 | `CONTINUE` 为空语句；`RETURN` 保持过程返回；`STOP` / `PAUSE` 走 `stop.h` 运行时封装 |

### 3.7 I/O、FORMAT 与文件单元

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| `PRINT` / 列表定向输出 | 约 169 个文件 | 生成 `f2c::write(6), ...`；按 Fortran 列表定向间距、逻辑值、字符连续项规则输出 |
| `WRITE` | 约 343 个文件 | 生成 `f2c::write(unit[, fmt])` builder；支持格式化、列表定向、unformatted、内部 WRITE（`f2c::sprintf`）和隐含 DO |
| `READ` | 约 41 个文件 | 生成 `f2c::read(unit[, fmt])` builder；支持列表定向、格式化、unformatted、END/ERR/IOSTAT 结果 |
| `FORMAT` 标签和内联格式 | 约 320 个文件 | 解析 I/F/E/D/G/A/L/X/斜杠/重复计数/嵌套括号；转换为 printf/scanf 或运行时格式解释 |
| 文件 `OPEN` / `CLOSE` | 约 34 个文件 | 生成 `f2c::open(unit).file(...).status(...).access(...).form(...).recl(...)` 和 `f2c::close(unit)` |
| `REWIND` / `BACKSPACE` / `ENDFILE` | 约 11 个文件 | 生成 `f2c::rewind`、`f2c::backspace`、`f2c::endfile`；由 `UnitManager` 保持 unit 到 `FILE*` 映射 |
| `INQUIRE` | 约 5 个文件 | 生成 `f2c::inquire(unit)` 或 `f2c::inquire_file(path)` builder；支持 `EXIST`、`OPENED`、`NAME`、`NUMBER` 等查询 |
| `ERR=` / `END=` / `IOSTAT=` | 约 29 个文件 | I/O 后检测错误、EOF 和状态码；按标签跳转或写入 IOSTAT 变量 |
| 内部 WRITE/READ | 约 21 个文件 | 简单目标用 `f2c::sprintf` 构建器（runtime 格式化，析构时空格填充）；子串目标仍用 temp buffer + 逐字符拷贝 |

### 3.8 表达式、运算符和内建函数

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| 算术表达式和混合类型运算 | 大量测试 | 按 Fortran 类型提升规则生成 C++ 表达式；整数除法、实数除法和双精度常量后缀必须区分 |
| 关系/逻辑运算符 | 约 85 个文件 | `.EQ.`、`.NE.`、`.LT.`、`.LE.`、`.GT.`、`.GE.` 映射到比较；逻辑运算映射到布尔或 `f2c_logical` 兼容表达式 |
| 字符串拼接 `//` | 约 10 个文件 | 使用 `f2c_string<N+M>` 或运行时拼接，保持定长空格填充后再拼接的语义 |
| 数学内建函数 | 约 45 个文件 | `ABS`、`SQRT`、`SIN`、`COS`、`TAN`、`ATAN2`、`EXP`、`LOG` 等映射到 `std::` 或 `f2c_*` 包装 |
| 类型转换内建 | 多个测试 | `INT`、`IFIX`、`IDINT`、`REAL`、`FLOAT`、`DBLE` 等按 Fortran 截断/舍入规则转换 |
| 字符串内建 | 多个测试 | `LEN`、`INDEX`、`ICHAR`、`CHAR`、`LNBLNK`、`LGE/LGT/LLE/LLT` 使用 `fortran_string.h` 运行时 |
| 位/整数内建目标 | 若干测试 | `IAND`、`IOR`、`IEOR`、`BTEST` 等应映射到定宽整数位运算，并保留 Fortran 逻辑结果 |

### 3.9 非标准和方言兼容需求

| Fortran 特性 | 测试覆盖 | C++ 等效实现需求 |
|--------------|----------|------------------|
| ifort 风格实参/形参不匹配 | 多个 `arg_mismatch_*` 用例 | ABI 层不得因 C++ 静态类型不一致而拒绝编译；调用方统一传地址，被调用方按自身声明解释 |
| 结构体/RECORD 扩展 | 少量未黑名单 `.f` 涉及 | 后续支持时应映射为 C++ `struct`，保持字段顺序、嵌套和数组字段布局 |
| 长行、注释、固定格式续行 | 多个测试 | 固定格式仅列 1-72 有效，列 6 续行，列 1 注释；自由格式 `&` 续行由 F90 路径处理 |
| 直接访问、顺序访问、格式化/非格式化 I/O | 多个文件 I/O 测试 | `UnitManager` 必须保存 `ACCESS`、`FORM`、`RECL`、`POSITION` 等 open specifier 并影响后续 READ/WRITE |

## 4. 近期实现进展 (2026-06-10)

### 4.1 运算符优先级
解析器已实现 Pratt 风格优先级爬升（`**` > `* /` > `+ -` > `//` > 比较 > `.NOT.` > `.AND.` > `.OR.` > `.EQV.`），`**` 右结合。解决了 `i*10+j` 被误解析为 `i*(10+j)` 的问题。

### 4.2 嵌套隐含 DO
- 内层 lambda 通过 `[&, j]` 显式值捕获外层循环变量，消除悬垂引用。
- `ido_ref(start, end, step, var)` 用于 `(i,i=2,3)` 模式（循环变量即输出值）。

### 4.3 内部 WRITE
- 新 `f2c::sprintf(buf, fmt), items;` 构建器，runtime 负责格式化、去新行、空格填充。
- 生成代码简洁：`f2c::sprintf(buf, "(i3)"), num;`

### 4.4 I/O 格式转换
- `fortran_format_to_printf`：修复 Fortran `''` 双引号反转义（`''` → `'`）。
- `fortran_format_to_scanf`：根据 `F2C_INTEGER_IS_I8`/`F2C_REAL_IS_DOUBLE` 宏输出对应 scanf 格式符。
- `write_builder` 析构函数输出 trailing 文字（如格式末尾的 `)`）。
- `f2c_string` 格式输出使用 `fwrite(data, 1, capacity, fp)` 而非 `fprintf("%s")` 避免遇 `\0` 截断。

### 4.5 DIMENSION 隐式类型
`_emit_declaration` 对无显式类型的 DIMENSION 声明的变量按首字母 I-N → INTEGER 规则推断类型。
