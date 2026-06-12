# IOSTAT 变量类型不匹配修复

## 问题描述

当 Fortran 代码使用 `integer*4 ios` 声明 IOSTAT 变量时，生成的 C++ 代码中 `ios` 类型为 `f2c_i4`（即 `int32_t`），但 runtime 的 `iostat()` 方法只接受 `f2c_integer&`（`--int8` 模式下为 `int64_t`），导致编译错误：

```
error: cannot bind non-const lvalue reference of type 'f2c_integer&' {aka 'long int&'}
       to a value of type 'f2c_i4' {aka 'int'}
```

## 触发条件

- 使用 `--int8` 使 `f2c_integer = int64_t`
- Fortran 代码显式声明 `integer*4`（映射到 `f2c_i4 = int32_t`）
- 该变量用于 `IOSTAT=` 说明符

## 修复方案

在 `runtime/common.h` 中引入类型擦除的 `iostat_var` 结构体，通过 `void*` + `elem_size` 的方式存储任意整数类型的引用：

```cpp
struct iostat_var {
    void* ptr = nullptr;
    size_t elem_size = 0;

    bool is_bound() const { return ptr != nullptr; }

    template<typename T>
    void bind(T& v) {
        ptr = &v;
        elem_size = sizeof(T);
    }

    void assign(f2c_integer val) {
        if (!ptr) return;
        if (elem_size == sizeof(f2c_integer))
            *static_cast<f2c_integer*>(ptr) = val;
        else if (elem_size == sizeof(int32_t))
            *static_cast<int32_t*>(ptr) = static_cast<int32_t>(val);
        else if (elem_size == sizeof(int16_t))
            *static_cast<int16_t*>(ptr) = static_cast<int16_t>(val);
        else if (elem_size == sizeof(int8_t))
            *static_cast<int8_t*>(ptr) = static_cast<int8_t>(val);
    }
};
```

将各 IO builder 的 `iostat()` 方法改为模板：

```cpp
template<typename T>
read_builder& iostat(T& v) { iostat_ptr.bind(v); return *this; }
```

替换所有 `*iostat_ptr = val;` 写回操作为 `iostat_ptr.assign(val);`。

## 涉及文件

| 文件 | 修改内容 |
|------|----------|
| `deepf2c/runtime/common.h` | 新增 `iostat_var` 结构体 |
| `deepf2c/runtime/io.h` | `open_builder::iostat()` / `read_builder::iostat()` 及写回 |
| `deepf2c/runtime/write.h` | `write_builder::iostat()` 及写回 |
| `deepf2c/runtime/namelist.h` | `namelist_read_builder::iostat()` 及写回 |

## 影响范围

- 仅影响 `IOSTAT=` 说明符与较小 kind 整数联用的场景
- 所有现有 PASS 测试不受影响（`iostat_var` 兼容 `f2c_integer` 同样工作）
- 无需修改代码生成器（generator.py）：生成的 `.iostat(ios)` 调用直接通过模板匹配到正确的重载

## 测试结果

```
read_iostat_end_err_1 ... PASS
```
