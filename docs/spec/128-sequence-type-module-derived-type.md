# F90 Module + SEQUENCE Derived Type 支持

## 问题描述

`test/sequence_type.f90` 包含一个 Fortran 90 模块 `seq_mod`，其中定义了两种 `SEQUENCE` 类型（`seq_point` 和 `seq_data`）以及操作这些类型的子程序。SEQUENCE 类型要求组件按声明顺序排列且不进行重排，常出现于 COMMON 块中。之前该案例被标记为 C++ 编译失败。

## 实际情况

经测试，当前管线已完全支持此用例，所有 5 个 Phase 均通过：

1. CMake 配置 ✅
2. Fortran 编译 ✅（gfortran）
3. 转换 ✅（Fortran → C++）
4. C++ 编译 ✅
5. 运行对比 ✅（Fortran 与 C++ 输出一致）

## 生成代码分析

`seq_mod` 被正确转换为：

### 模块类型定义

```cpp
struct seq_point {
    f2c_real x;
    f2c_real y;
    f2c_integer id;
    f2c_real z;
};

struct seq_data {
    f2c_integer n;
    f2c_real value;
    f2c_double dval;
};
```

- SEQUENCE 类型的组件顺序被保留（声明顺序即为内存布局）
- 所有类型使用 `f2c_*` 类型别名以支持 `--int8`/`--real8` 模式
- 结构体默认零初始化（`= {}`）

### 模块子程序

- `PRINT_SEQUENTIAL_OFFSETS()` 被生成为无参 `void` 函数
- `USE_SEQ(p)` 使用 `void*` 参数策略，内部通过 `static_cast<seq_point*>` 恢复类型
- I/O 语句使用 `f2c::write` 链式调用

### PROGRAM main

- 主程序生成在 `extern "C" { ... }` 块内作为 `int main(int argc, char** argv)`
- 局部变量零初始化
- 输出格式正确转换

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| 无 | 无需修改，管线已完全支持 |

## 影响

- **已通过**：`test/sequence_type.f90`（Fortran ↔ C++ 输出一致）
- SEQUENCE 类型 + F90 module + derived type 的组合场景已覆盖
- 未引入其他回归
