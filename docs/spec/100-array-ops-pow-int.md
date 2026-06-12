# array_ops: pow_int 对 arr1d 的支持

## 问题描述

`test/array_ops.f90` 中包含了数组的幂运算（`a ** 2`），生成的 C++ 代码为 `f2c::pow_int(_aw_a_23, 2)`，其中 `_aw_a_23` 的类型是 `f2c::arr1d<f2c_real>`。

但 `pow_int(x, m)` 模板函数按值接收参数 `x`，而 `arr1d<T>` 的拷贝构造函数被删除（`arr1d(const arr1d&)=delete`），导致编译失败：

```
error: use of deleted function 'f2c::arr1d<T>::arr1d(const f2c::arr1d<T>&)'
```

## 修复方案

在 `deepf2c/runtime/array.h` 中为 `arr1d<T>` 添加 `pow_int` 重载，实现逐元素的整数次幂运算：

```cpp
template<typename T> arr1d<T> pow_int(const arr1d<T>& a, f2c_integer m){
    arr1d<T> r; r.allocate(a.extent);
    for(f2c_integer i=0;i<a.extent;i++) r(i+1)=f2c::pow_int(a(i+1),m);
    return r;
}
```

## 文件修改

- `deepf2c/runtime/array.h`：在 arr1d 全部运算符重载之后、arr2d 定义之前，添加 `pow_int(arr1d<T>, f2c_integer)` 重载

## 影响

- `array_ops.f90`：从 C++ 编译失败 → PASS
