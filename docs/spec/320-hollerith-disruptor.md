# fix: hollerith_disruptor — Hollerith constants in DATA array with 4HEMA and 2H   integer encoding

## 问题描述

测试用例 `test/hollerith_disruptor.f` 在子程序 `foo` 中使用 Hollerith 常量对整型数组进行 DATA 初始化：

```fortran
      subroutine foo
      dimension MA1H(2), MCB(7)
      DATA   MCB/ 7*0 /, MA1H/ 4HEMA ,2H   /
      print*, MA1H
      end

      program blabla
      call foo
      end
```

`MA1H(1)` 初始化为 `4HEMA`（4 字节 Hollerith），`MA1H(2)` 初始化为 `2H   `（2 字节 Hollerith）。在 `-i8`（8 字节整数）模式下，这两个 Hollerith 常量应被编码为 64 位整数字面量，并且 `print*, MA1H` 应该正确输出这两个值。

## 实现现状

该用例在已有实现中直接 PASS，无需修改。

### 解析阶段

lexer 正确识别 `4HEMA` 和 `2H   ` 为 Hollerith 常量，生成 `Literal` AST 节点（`lit_type: "HOLLERITH"`）。DATA 语句中的多目标初始化（同时初始化 MCB 和 MA1H）被正确解析。

### 代码生成阶段

`_hollerith_to_int_str()` 函数将 Hollerith 字符串按小端序打包为整数字面量：

- `4HEMA` → `2314885530820627781`（"EMA " 作为 64 位整数的十进制表示）
- `2H   ` → `2314885530818453536`（"  " 作为 64 位整数的十进制表示）

生成的 C++ 代码使用 `f2c::data_var<f2c_integer>` 进行静态初始化，并通过 `f2c::write(6)` 结合 `f2c::ido` 循环输出数组内容。

## 测试结果

```text
$ python3 run.py hollerith_disruptor --int8 --real8 --clean --run diff

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] hollerith_disruptor ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_hollerith_disruptor_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS hollerith_disruptor
```

输出对比：

| 来源 | 输出 |
|------|------|
| ifort | `2314885530820627781   2314885530818453536` |
| C++  | `2314885530820627781   2314885530818453536` |

## 变更文件

无代码变更。该用例在现有实现中直接 PASS，已有 Hollerith 常量处理逻辑覆盖了此场景。
