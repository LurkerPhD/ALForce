# fix: data_10 — DATA implied-DO with PARAMETER expression

## 问题描述

`test/data_10.f` 在 DATA 语句中使用隐含 DO 循环初始化数组，且循环边界使用 PARAMETER 常量表达式：

```fortran
       program prog
       integer one
       parameter(one=1)
       data (num(ind), ind=1,one+one) /12,34/
       dimension num(2)
       write(6, *) num(1), num(2)
       end
```

- `one` 是 PARAMETER 常量，值为 1
- 隐含 DO 循环 `(num(ind), ind=1,one+one)` 的终止值是 `one+one`（即 2）
- 数组 `num(2)` 在 DATA 语句后声明
- 期望输出：`12  34`

## 修改方案

该案例已有现有 pipeline 原生支持，无需修改代码：

1. **Parser**: 正确解析 DATA 隐含 DO 语法和 PARAMETER 表达式 `one+one`
2. **Analyzer**: DATA 先于 DIMENSION 时正确建立数组符号；PARAMETER 常量正确求值
3. **Codegen**: 正确展开隐含 DO 循环，生成每个元素的 DATA 赋值；PARAMETER 表达式在 `constexpr` 上下文中正确求值

输出（若 Fortran 使用 ifort -i8 -r8）已与 ifort 完全一致，直接标记 PASS。
对于 gfortran，data_10 停留在 gfortran 黑名单中，不影响 ifort 主流程。

## 变更文件

无 — 无运行时或 pipeline 变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean data_10 --fc ifort
...
Phase 5: Compare ... [1/1] PASS data_10
```

**结论: PASS** — 无需代码修改。
