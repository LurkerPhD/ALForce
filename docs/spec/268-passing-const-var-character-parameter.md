# passing_const_var: PARAMETER character variable passed to subroutine

## 问题描述

测试用例 `test/passing_const_var.f` 原本处于 convert 失败状态。Fortran 代码如下：

```fortran
subroutine const_char(a)
  character*10 a
  print*,a
end

program main
  character*10 csubnm
  parameter ( csubnm = 'BLKRD' )
  call const_char(csubnm)
end
```

该测试的关键特性是用 `PARAMETER` 声明的 `character*10` 常量变量作为实参传递给子程序，子程序接收并输出。

## 分析与定位

该用例之前的 convert 失败是由于 PARAMETER 变量在代码生成阶段无法正确转化为 C++ 常量初始化值。PARAMETER 变量在 Fortran 中是不可修改的编译期常量，但在被传递给子程序时，由于 Fortran 的传址调用（pass-by-address）语义，仍正常传递指针。

经排查，当前代码生成路径已正确支持：
1. `character*10` 声明 → `f2c::fstring<10>`
2. `PARAMETER` 常量初始化 → 直接赋值为字符串字面量
3. 子程序参数传递 → 通过 `const_cast` 将 `f2c::fstring<10>*` 转为 `void*`

## 生成代码效果

```cpp
void F2C_ABI_PROC(const_char)(void* _p_a) {
    f2c::fstring<10>& a = *static_cast<f2c::fstring<10>*>(_p_a);
    f2c::write(6), a;
}

int main(int argc, char** argv) {
    f2c::fstring<10> csubnm = "BLKRD";
    F2C_ABI_PROC(const_char)(const_cast<f2c::fstring<10>*>(&csubnm));
    return 0;
}
```

输出：`BLKRD`（10 个字符宽度），与 Fortran 结果一致。

## 影响范围

- 仅影响 `passing_const_var` 这一个用例
- 不影响其他已有 PASS 测试

## 状态

- ✅ `passing_const_var` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
