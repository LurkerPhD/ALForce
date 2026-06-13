# fix: data_28 — Implied DO in DATA statement with multiple arrays

## 问题描述

`data_28.f` 包含带有多个隐式DO循环的DATA语句：

```fortran
program prog
dimension nums1(2)
dimension nums2(2)
data (nums1(i), i=1,2), (nums2(i), i=1,2) /1,2,3,4/
write(6, *) (nums1(i), i=1,2), (nums2(i), i=1,2)
end
```

DATA语句将1,2赋给nums1，3,4赋给nums2。转换后需输出 `1 2 3 4`。

## 修改方案

无需修改。`data_28` 的DATA隐式DO解析已在之前的DATA基础设施中完成（data_20, data_23, data_24等案例实现了嵌套隐式DO的DATA支持）。该案例仅涉及多个顶级隐式DO组，由现有代码正确处理。

生成的C++代码正确地：
- 为每个隐式DO组生成独立的展开循环
- 按顺序为每个数组赋值对应的DATA值
- 输出时使用 `f2c::ido()` lambda 展开

## 变更文件

无代码变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean data_28
...
Phase 5: Compare — PASS data_28
```
