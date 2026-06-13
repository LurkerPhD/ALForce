# fix: do-loop-param-expr-bounds — DO loop with PARAMETER constant expressions as bounds

## 问题描述

`test/dostep.f` 测试 DO 循环使用 PARAMETER 常量表达式作为循环边界：

```fortran
      program tmp
        integer p1,p2
        parameter (block_p=200, pp=1000)
        do p1 = block_p+1, pp, block_p
            p2 = p1 + block_p - 1
            print*, p1, p2
          end do
      end program tmp
```

关键特性：
- 循环起始、终止、步长全部使用 PARAMETER 常量算术表达式（`block_p+1`, `pp`, `block_p`）
- PARAMETER 常量 `block_p` 和 `pp` 未显式声明类型，遵循 Fortran 隐式类型规则（b → REAL, p → REAL）
- 预期输出三行：201 400, 401 600, 601 800, 801 1000

## 修改方案

无需修改。现有 pipeline 已正确处理：
1. PARAMETER 常量声明为 `constexpr f2c_real`（符合隐式 REAL 类型）
2. DO 循环翻译为 `for (p1 = (block_p + 1); p1 <= pp; p1 += block_p)`
3. `print*, p1, p2` 翻译为 `f2c::write(6), p1, p2;`

## 变更文件

无。该案例已在现有 pipeline 中 PASS。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean dostep
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS dostep
```
