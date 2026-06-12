# 新增 PASS: select_case1 (SELECT CASE)

## 问题描述

Fortran `SELECT CASE` 语句在 `select_case`
系列测试中一直编译失败。以 `select_case1.f` 为例：

```fortran
select case (locatecode(1))
  case (2958,8009,4701,5959,9200,4801)
     nSides = 2
  case (5508)
     nSides = 4
  case (4108)
     nSides = 5
  case (7308)
     nSides = 6
  case default
     nSides = 0
end select
```

该案例经过修改后在当前版本已能够正确编译、转换并输出一致的结果。

## 当前实现方式

`SELECT CASE` 在代码生成阶段（`step6_generate.py`）被转换为 `if-else if-else` 链：

- `select case (expr)` → `if (expr == val1 || expr == val2 || ...)`
- 多值 `case (v1, v2, v3)` → 展开为逻辑 OR 条件
- `case default` → `else` 分支

## 文件变更

无 — 该修复依赖的是 previous pipeline 阶段的完善（parser / generator 对 SELECT CASE 的已有支持）。

## 影响范围

- `select_case1.f` — 从 C++ 编译失败转为 PASS

## 状态

- [x] gfortran 编译: 通过
- [x] 管道转换: 通过
- [x] C++ 编译: 通过
- [x] 输出对比: 一致
- 最终: **PASS**
