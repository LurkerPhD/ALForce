# DeepF2C — ABI 等效性详细规范

> 本章是 DeepF2C 的最核心技术规格——定义了 Fortran 与 C++ 在二进制接口层面等价的所有细节。

## 1. ABI 等效性定义

对于一个 Fortran 函数 `FOO(a, b, c)` 和转换后的 C++ 函数 `foo(a, b, c)`，满足：

1. **调用约定一致**：参数传递方式、寄存器使用、栈布局相同
2. **符号修饰一致**：链接器可见的符号名相同（通过 `extern "C"` 保证）
3. **类型内存布局一致**：大小、对齐、填充相同
4. **可互相替换**：在共享库中可以被彼此替换调用

## 2. 命名约定（Name Mangling）

### 2.1 函数/子程序符号名

| 编译器 | 平台 | 大小写 | 后缀 | 示例 (`MY_SUB`) |
|--------|------|--------|------|-----------------|
| **gfortran** | Linux | 小写 | `_` | `my_sub_` |
| **gfortran** | MinGW | 小写 | `_` | `my_sub_` |
| **ifort** | Linux | 小写 | `_` | `my_sub_` |
| **ifort** | Windows 默认 | 大写 | 无 | `MY_SUB` |
| **ifort** | Windows `/names:lowercase` | 小写 | `_` | `my_sub_` |

### 2.2 COMMON 块符号名

| 编译器 | 命名 COMMON `/foo/` | 空白 COMMON（无名） |
|--------|---------------------|---------------------|
| gfortran Linux | `foo_` | `__BLNK__` / `_BLNK__` |
| gfortran MinGW | `foo_` | `_BLNK__` |
| ifort Linux | `foo_` | `_BLNK__` |
| ifort Windows 大写 | `FOO` | `_BLNK__` |
| ifort Windows 小写 | `foo_` | `_BLNK__` |

### 2.3 MODULE 过程符号名

| 场景 | gfortran | ifort |
|------|----------|-------|
| `MODULE mod` 中的 `sub` | `__mod_MOD_sub` | `mod_mp_sub_` |

### 2.4 下划线冲突

普通名 `my_sub` → `my_sub_`（单下划线后缀）。
若函数名本身以 `_` 结尾（如 `my_sub_`）：
- gfortran: `my_sub__`（双下划线后缀）
- ifort Linux: `my_sub_`（单下划线，与原名相同）

## 3. 参数传递规范（`void*` 策略）

> **关键设计**：为了支持 Fortran 调用时的类型不匹配（ifort 常见模式），
> 所有函数参数统一使用 `void*` 传递。被调用方内部通过 `static_cast` 恢复实际类型。

### 3.1 标量参数

```fortran
SUBROUTINE add(a, b, result)
  REAL, INTENT(IN) :: a, b
  REAL, INTENT(OUT) :: result
```

```cpp
// 统一使用 void* 接口
extern "C" void add_(void* a, void* b, void* result) {
    f2c_real& ra = *static_cast<f2c_real*>(a);
    f2c_real& rb = *static_cast<f2c_real*>(b);
    float& rresult = *static_cast<f2c_real*>(result);
    rresult = ra + rb;
}
```

### 3.2 类型不匹配场景

```fortran
! 调用方传 INTEGER，被调用方声明 REAL
program main
  integer a
  a = 1065353216       ! IEEE 754 中 1.0f 的 bit 表示
  call sub(a)
end

subroutine sub(x)
  real x               ! 被调用方按 REAL 解释
  write(6, *) x
end
```

```cpp
// 调用方
int main() {
    f2c_integer a = 1065353216;
    sub_(&a);           // void* 接受任何指针类型
}

// 被调用方 — 按自己的声明解释
extern "C" void sub_(void* x_ptr) {
    f2c_real& x = *static_cast<f2c_real*>(x_ptr);
    printf("%g\n", x);  // 输出 1.0
}
```

### 3.3 字符串参数（隐藏长度）

Fortran 为每个 `CHARACTER` 参数在末尾附加一个隐藏的 `int` 长度参数：

```fortran
SUBROUTINE print_msg(msg, label)
  CHARACTER(*) :: msg
  CHARACTER(10) :: label
```

```cpp
// void* 接口 + 隐藏长度参数（长度仍按 int 值传递）
extern "C" void print_msg_(void* msg, void* label, int len_msg, int len_label) {
    char* c_msg = static_cast<char*>(msg);
    char* c_label = static_cast<char*>(label);
    // ...
}
```

### 3.4 大返回值（COMPLEX / 派生类型）

超过寄存器宽度的返回值通过**隐藏的第一个参数**（指向返回值空间的指针）传递：


```fortran
FUNCTION make_complex(r, i)
  COMPLEX :: make_complex
  REAL :: r, i
```

```cpp
// 隐藏首参数 + void* 接口
extern "C" void make_complex_(void* __result, void* r, void* i) {
    auto& res = *static_cast<f2c_complex*>(__result);
    float& rr = *static_cast<f2c_real*>(r);
    float& ri = *static_cast<f2c_real*>(i);
    res.r = rr;
    res.i = ri;
}
```

### 3.5 交替返回（Alternative Return）

```fortran
SUBROUTINE sub(a, *, b, *)
  IF (a < 0) RETURN 1
  IF (b < 0) RETURN 2
```

```cpp
// void* 接口 + int* 交替返回标签
extern "C" void sub_(void* a, void* b, int* _ret_label1, int* _ret_label2) {
    f2c_real& ra = *static_cast<f2c_real*>(a);
    f2c_real& rb = *static_cast<f2c_real*>(b);
    if (ra < 0) { *_ret_label1 = 1; return; }
    if (rb < 0) { *_ret_label2 = 1; return; }
}
// 调用方:
int _rl1 = 0, _rl2 = 0;
sub_(&x, &y, &_rl1, &_rl2);
if (_rl1 == 1) goto label_10;
if (_rl2 == 1) goto label_20;
```

## 4. 平台调用约定差异

### 4.1 x86_64 寄存器使用

| 参数位置 | Linux (System V) | Windows (Microsoft x64) |
|---------|------------------|------------------------|
| 整数 1 | RDI | RCX |
| 整数 2 | RSI | RDX |
| 整数 3 | RDX | R8 |
| 整数 4 | RCX | R9 |
| 浮点 1-4 | XMM0-XMM3 | XMM0-XMM3 |
| 返回值(整数) | RAX | RAX |
| 返回值(浮点) | XMM0 | XMM0 |
| Shadow space | 无 | 32 字节（调用者分配） |

### 4.2 数据模型

| 类型 | Linux LP64 | Windows LLP64 |
|------|-----------|---------------|
| `long` | 64 bit | 32 bit |
| `int` | 32 bit | 32 bit |
| 指针 | 64 bit | 64 bit |

> DeepF2C 统一使用 `int32_t` / `int64_t` 等定宽类型避免 LP64/LLP64 差异。

## 5. 动态库导出/导入

```cpp
// 生成的跨平台头文件宏
#if defined(_WIN32) || defined(_WIN64)
  #ifdef F2C_EXPORTS
    #define F2C_API __declspec(dllexport)
  #else
    #define F2C_API __declspec(dllimport)
  #endif
#else
  #define F2C_API __attribute__((visibility("default")))
#endif

extern "C" F2C_API void MY_SUB(void* _p_x, void* _p_y);
```

## 6. COMMON 块 ABI 策略

### 6.1 跨文件共享

```
  file_a.f:  COMMON /blk/ a, b      ─┐
  file_b.f:  COMMON /blk/ x, y      ─┼─→ 同一块内存 (blk_)
  file_c.cpp: extern "C" struct {   ─┘
                  float a; float b;
              } blk_;
```

### 6.2 不同文件布局不一致

当不同文件为同名 COMMON 声明不同的变量布局时，C++ 侧使用最大尺寸 union：

```cpp
struct mixed_max_t {
    union {
        struct { int32_t ia; int32_t ib; };  // File A 视图
        struct { int32_t ja; float   rb; };  // File B 视图
        struct { float   rx; int32_t kx; };  // File C 视图
    };
};
```

## 7. C++ 辅助类型定义

```cpp
// runtime/common.h — 由生成端宏配置，S6 复制到输出 runtime/ 目录

// Complex 类型（与 Fortran 内存布局一致）
struct f2c_complex  { f2c_real r, i; };
struct f2c_dcomplex { f2c_double r, i; };

// Fortran 内建函数映射
inline float  f2c_sign_float(float a, float b)  { return b>=0 ? fabsf(a) : -fabsf(a); }
inline double f2c_sign_double(double a, double b){ return b>=0 ? fabs(a) : -fabs(a); }
inline int    f2c_sign_int(int a, int b)         { return b>=0 ? abs(a) : -abs(a); }
inline int    f2c_mod_int(int a, int b)          { return a % b; }
inline int    f2c_nint(float a)                  { return (int)(a>=0 ? a+0.5f : a-0.5f); }
```

## 6. 类型宽度宏 (`--int8` / `--real8`)

### 6.1 宏定义

| 宏 | 含义 | 影响 |
|----|------|------|
| `F2C_INTEGER_IS_I8` | Fortran `-fdefault-integer-8` | `f2c_integer` = `int64_t`（默认 `int32_t`） |
| `F2C_REAL_IS_DOUBLE` | Fortran `-fdefault-real-8` | `f2c_real` = `double`（默认 `float`） |

### 6.2 格式符适配

| 场景 | 默认（int32） | `F2C_INTEGER_IS_I8` |
|------|-------------|---------------------|
| `fortran_format_to_scanf` `I` 格式 | `%d` | `%lld`（Linux LP64 `int64_t=long` 用 `%ld`） |
| `fortran_format_to_scanf` `F/E/D/G` | `%f` / `%g` | `%lf` / `%lg`（`F2C_REAL_IS_DOUBLE`） |
| `F2C_FMT_INTEGER`（printf） | `" %12d"` | `"%21ld"`（Linux）/ `"%21lld"`（Windows） |

### 6.3 平台差异

| 平台 | `int64_t` 对应类型 | printf/scanf 格式 |
|------|-------------------|------------------|
| Linux x86_64 (LP64) | `long` | `%ld` |
| Windows (LLP64) | `long long` | `%lld` |

生成器中 `_emit_includes()` 根据 `self.platform` 选择正确的格式宏。
