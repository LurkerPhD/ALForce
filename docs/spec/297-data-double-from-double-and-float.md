# fix: data-double-from-double-and-float — DATA DOUBLE PRECISION with mixed float/double literals in BLOCK DATA

## 问题描述

`test/data_double_from_double_and_float.f`:

```fortran
program data
common/misc/ skip(10,2)
double precision skip
integer*4 i
do i=1,10
  write(*,*) skip(i,1), skip(i,2)
enddo
end

block data
common/misc/ skip(10,2)
double precision skip
data ((skip(i,j),i=1,10),j=1,2)/0.,3.,8*0.,1.d10,1.d10,2.,7*0./
end
```

该案例包含：
1. BLOCK DATA 中使用 DATA 语句初始化 COMMON 块中的 DOUBLE PRECISION 数组
2. DATA 隐含 DO 循环（双重嵌套 implied-do）
3. DATA 值列表中混合使用 float 字面量（`0.`, `3.`, `2.`）和 double 指数记法（`1.d10`）
4. 使用重复计数语法（`8*0.`, `7*0.`）

## 修改方案

不需要修改任何代码。该案例所需的 DATA implied-do、COMMON DATA 初始化、BLOCK DATA 支持以及 DOUBLE PRECISION 类型处理已在之前的修复中实现：

- `data_06` — COMMON DATA 函数间优先级
- `data_07` — COMMON DATA 一次性初始化
- `data_26` — COMMON DATA 顺序
- `data_28` — implied-do DATA 多数组
- `data_29` — DATA implied-do 步长
- `296-data-implied-do-step` — 隐含 DO 步长修复

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| 无 | 无需修改，已有代码已正确处理 |

## 测试结果

```
$ python3 run.py --run diff data_double_from_double_and_float --fc ifort --int8 --real8 --clean
    [1/1] PASS data_double_from_double_and_float

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.4s
3 Convert                1       1       0       0       0     0.3s
4 C++ Build              1       1       0       0       0     0.9s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     3.7s
```
