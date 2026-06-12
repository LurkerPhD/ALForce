# 2int: 修复 ArrayConstructor 赋值给数组切片的转换

## 问题描述

`test/2int.f` 在 PROGRESS.md 中标记为"C++编译失败 (build)"。

Fortran 源代码如下：

```fortran
      program main
      integer gm2def(1:40)
      
      gm2def(1:40) = (/
     *  9801 ,  98 ,  506 , 1 , ! CFAST
     *  9301 ,  93 ,  607 , 1 , ! CFASTP
     *  8308 ,  83 ,  405 , 2 , ! CHBDYE
     * 10808 , 108 ,  406 , 2 , ! CHBDYG
     * 10908 , 109 ,  407 , 2 , ! CHBDYP
     *  2008 ,  20 ,  703 , 1 , ! CIFHEX
     *  1808 ,  18 ,  702 , 1 , ! CIFPENT
     *  2908 ,  29 ,  704 , 1 , ! CIFQDX
     *  1708 ,  17 ,  701 , 1 , ! CIFQUAD
     *  1001 ,  10 ,   65 , 1 /)! CMASS1
      write(*,*)'sizeof error'
      end
```

该测试验证数组构造器 `(/ ... /)` 赋值给数组切片的转换。

## 原因分析

1. `_emit_assignment()` 检测到 target 为 `ArrayRef` 且包含范围下标 `(1:40)`，进入数组切片处理分支（行 5113-5173）
2. 该分支创建循环体并调用 `_expr_str()` 对 `ArrayConstructor` 求值，但 `_expr_str()` 不支持 `ArrayConstructor` 节点，生成 `/*?*/` 占位符
3. C++ 产生无效代码：`gm2def[(_s0 - 1)] = /*?*/;`

## 修复

在 `deepf2c/codegen/generator.py` 的 `_emit_assignment()` 方法中，数组切片处理分支检测 value 是否为 `ArrayConstructor`。若是，绕过循环机制，直接生成 `std::copy` 批量赋值：

1. 提取 `ArrayConstructor` 的 values 列表为逗号分隔的初始化列表
2. 从目标数组变量的声明维度计算总元素数
3. 从切片的第一个范围下界计算起始偏移量
4. 使用 `_local_var_types` 获取正确的元素类型（而非隐含类型规则）
5. 生成 `{ elem_type const _f2c_tmp[] = {items}; std::copy(&_f2c_tmp[0], &_f2c_tmp[0] + total, &arr[start_idx]); }`

### 修改文件

- `deepf2c/codegen/generator.py`：在数组切片处理分支中添加 `ArrayConstructor` 检测和批量赋值

### 生成的 C++ 代码

```cpp
f2c_integer gm2def[40] = {0};
{ f2c_integer const _f2c_tmp[] = {9801, 98, 506, 1, 9301, 93, 607, 1, 8308, 83, 405, 2, 10808, 108, 406, 2, 10908, 109, 407, 2, 2008, 20, 703, 1, 1808, 18, 702, 1, 2908, 29, 704, 1, 1708, 17, 701, 1, 1001, 10, 65, 1}; std::copy(&_f2c_tmp[0], &_f2c_tmp[0] + 40, &gm2def[(1 - 1)]); }
```

## 影响

- 新增 PASS：1（2int）
- C++编译失败 → PASS
