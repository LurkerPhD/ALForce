# fix: data_26 — COMMON DATA initializer order: last definition wins with file-scope guard

## 问题描述

`test/data_26.f` 测试多个子程序对同一个 COMMON 块变量做 DATA 初始化时的优先级问题：

```fortran
subroutine sub1
save num2
common /cmn/ num3
data num1, num2, num3 /1, 2, 3/
write(6, *) num1, num2, num3
num1 = num1 + 10
num2 = num2 + 20
num3 = num3 + 30
end

subroutine sub2
common /cmn/ num3
data num3 /203/
write(6, *) num3
num3 = num3 + 1000
end

program prog
call sub1
call sub1
call sub2
call sub1
end
```

关键在于：`sub1` 中 DATA 设 `num3=3`，`sub2` 中 DATA 设 `num3=203`。Fortran 中多个 DATA 对同一 COMMON 变量初始化时，**后定义的覆盖先定义的**（链接顺序决定）。由于 `sub2` 在源文件中位于 `sub1` 之后，其 DATA 初始化 `num3=203` 最终生效。

期望输出（以 sub1 代码先出现的顺序）：
```
                     1                     2                   203
                    11                    22                   233
                   263
                    21                    42                  1263
```

第一次调用 sub1 时 num3 为 203（sub2 的 DATA 覆盖了 sub1 的 DATA），而非 3。

## 修改方案

本案例无需修改代码。现有实现已正确通过 `_f2c_comdata_init` 文件级守卫变量（spec 293：`291-common-data-init-guard.md` → `293-common-data-per-function-to-file-scope-guard.md`）实现：

1. 所有子程序共享同一个文件级 `_f2c_comdata_init` static bool 守卫
2. COMMON DATA 初始化按生成顺序执行：`sub1` 先设 `num3=3`，`sub2` 后设 `num3=203`
3. 守卫确保 DATA 只执行一次，最终 `num3=203` 生效

生成的 C++ 代码在 `sub1` 和 `sub2` 中均包含同一守卫块：
```cpp
if (!_f2c_comdata_init) {
    // DATA initialization for COMMON variables
    num3 = 203;    // 最后一个赋值的生效
    _f2c_comdata_init = true;
}
```

## 变更文件

无代码修改。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean data_26

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.4s
3 Convert                1       1       0       0       0     0.3s
4 C++ Build              1       1       0       0       0     0.9s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     3.7s
```

**PASS**
