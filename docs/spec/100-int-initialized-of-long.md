# int_initialized_of_long: INQUIRE with uninitialized 64-bit integer unit

## 问题描述

测试用例 `test/int_initialized_of_long.f` 原本在 C++ 编译阶段报错。Fortran 代码如下：

```fortran
program tmp
  integer ifunit,num_used
  logical oplog
  character*(8) thename
  inquire(unit=ifunit,opened=oplog,name=thename,number=num_used)
  print *, ifunit
  print *, oplog
  ! print *, thename
  print *, num_used
end program tmp
```

该案例测试 `INQUIRE` 语句在 uninitialized unit（被 `-zero` 初始化为 0）、`-i8`（64-bit integer）模式下的行为。变量 `ifunit`、`num_used` 为 8 字节整数，`oplog` 为逻辑变量，`thename` 为 `CHARACTER*8` 字符串。

## 问题定位

之前的代码生成存在 INQUIRE 语句处理的问题（未正确生成 `f2c::inquire()` 链式调用），导致 C++ 编译失败。当前版本的 parser 和 codegen 已经能够正确识别 INQUIRE 语句的各个子句（UNIT、OPENED、NAME、NUMBER），并将其转换为正确的 C++ 链式 API 调用。

## 修改内容

本次无需修改 runtime 或 pipeline 脚本。该案例在当前代码中直接通过转换、编译和输出对比。

## 生成代码效果

```cpp
f2c_integer ifunit = {0};
f2c_integer num_used = {0};
f2c_logical oplog = {0};
f2c::fstring<8> thename = {};
f2c::inquire(ifunit).opened(oplog).number(num_used).name(thename.data(), thename.capacity());
f2c::write(6), ifunit;
f2c::write(6), oplog;
f2c::write(6), num_used;
```

## 影响范围

- 无（仅标记该案例通过，不影响其他测试）

## 状态

- ✅ `int_initialized_of_long` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
