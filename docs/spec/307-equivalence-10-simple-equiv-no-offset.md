# fix: equivalence_10 — Simple EQUIVALENCE without offset already handled

## 问题描述

`test/equivalence_10.f` 包含简单的 `EQUIVALENCE (X, Y)` 用法（无偏移），涉及 COMMON 块变量和局部变量的等价：

```fortran
program prog
common /scr/ nc(2)
dimension nce(2)
dimension ns(2), nse(2)
save ns
dimension nl(2), nle(2)
equivalence (nc, nce), (ns, nse), (nl, nle)
```

首次转换即 PASS，无代码修改需求。

## 修改方案

无需修改代码。等价关系被正确识别：
- `nce` 别名为 `nc`（COMMON 块数组引用）
- `nse` 别名为 `ns`（SAVE 局部数组）
- `nle` 别名为 `nl`（局部数组）

生成的 C++ 代码：

```cpp
f2c::common_arr<f2c_integer, 2>& nce = nc;
f2c_integer* nle = nl;
f2c_integer* nse = ns;
```

## 变更文件

无 — 已有逻辑覆盖此 case。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean equivalence_10 --run diff --fc ifort
...
PASS equivalence_10
```
