# fix: data_byte — BYTE 与 CHARACTER*1 的 EQUIVALENCE + DATA 初始化

## 问题描述

**Fortran 源码** (`test/data_byte.f`):

```fortran
      program prog
      character*1 cx
      byte bx
      equivalence(bx, cx)
      data bx /88/
      write(6, '(a)') cx
      end
```

该案例测试以下特性组合：

1. **BYTE 声明** — `byte bx` 声明一个 1 字节的有符号整数
2. **CHARACTER*1 声明** — `character*1 cx` 声明一个单字符变量
3. **EQUIVALENCE** — `equivalence(bx, cx)` 将 `bx` 和 `cx` 映射到同一内存地址
4. **DATA 初始化** — `data bx /88/` 将 `bx` 初始化为 88
5. **A 格式写** — `write(6, '(a)') cx` 通过 CHARACTER 别名输出字符

核心语义：Fortran 中 `byte` 等价于 `integer*1`（1 字节有符号整数），与 `character*1` 占据相同内存大小（1 字节），因此可以 EQUIVALENCE。将 `bx` 设为 88（ASCII 88 = 'X'），通过 `cx` 输出得到字符 `X`。

预期输出：
```
X
```

## 修改方案

无需修改。该案例在现有 pipeline 中直接 PASS，说明已有组件正确支持：

- **类型系统** — `runtime/common.h` 中 `f2c_i1 = int8_t` 对应 BYTE/INTEGER*1
- **DATA 初始化** — `codegen/generator.py` 对 `data_var` 的生成支持 BYTE 类型
- **EQUIVALENCE 生成** — `codegen/generator.py` 正确处理 BYTE ↔ CHARACTER*1 的 reinterpret_cast 别名
- **A 格式输出** — `runtime/write.h` 的 `write_a_format()` 正确处理 `f2c_string<1>` 的输出

## 变更文件

无需变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean data_byte

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] data_byte ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_data_byte_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS data_byte
```

存量用例回归测试未受影响。
