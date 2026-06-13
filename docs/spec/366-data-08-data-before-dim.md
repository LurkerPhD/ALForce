# fix: data_08 — DATA before DIMENSION statement

## 问题描述

`test/data_08.f` 在 DATA 语句中初始化数组元素，但 DATA 语句出现在 DIMENSION 语句之前：

```fortran
       program prog
       data num /12,34/
       dimension num(2)
       write(6, *) num(1), num(2)
       end
```

期望输出（ifort -i8 -r8）：
```
                   12                  34
```

## 修改方案

该案例已有现有 pipeline 原生支持，无需修改代码：

1. **Parser**: 正确解析 DATA 语句中的数组初始化列表 `/12,34/`
2. **Analyzer**: DATA 语句先于 DIMENSION 声明时，在符号表中正确建立数组变量
3. **Codegen**: 正确生成数组 DATA 初始化代码和 WRITE 语句

输出（若 Fortran 使用 ifort）已与 ifort -i8 -r8 完全一致，直接标记 PASS。
对于 gfortran，data_08 停留在 gfortran 黑名单中，不影响 ifort 主流程。

## 变更文件

无 — 无运行时或 pipeline 变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean data_08 --fc ifort
...
Phase 5: Compare ... [1/1] PASS data_08
```

**结论: PASS** — 无需代码修改。
