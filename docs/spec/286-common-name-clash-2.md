# fix: common_name_clash_2 — Same variable name in different COMMON blocks with do-loop array write

## 问题描述

测试 `test/common_name_clash_2.f` 中变量 `num2` 同时出现在两个 COMMON 块中，但类型不同：

- `/cmn1/` 中 `num2` 是标量（`num1, num2`）
- `/cmn2/` 中 `num2(2)` 是数组（`num2(2), num3`）

且 `sub2show` 在 DO 循环中写入数组 `num2`：

```fortran
      subroutine sub2show
      common /cmn2/ num2(2), num3
      do i=1,2
        write(6, *) i, num2, num3
      enddo
      do i=3,4
        write(6, *) i, num2, num3
      enddo
      end
```

预期输出：
```
12                    34
                     1                    56                    78
                    90
                     2                    56                    78
                    90
                     3                    56                    78
                    90
                     4                    56                    78
                    90
```

## 修改方案

无需代码修改。现有实现已正确处理同名变量在不同 COMMON 块中的同名冲突：

1. **COMMON 块变量按子程序局部引用**：每个子程序在入口处通过 `reinterpret_cast` 从 COMMON 块存储偏移获取局部引用，`num2` 在 `sub1*` 中是标量引用，在 `sub2*` 中是 `common_arr` 引用，互不干扰
2. **DO 循环中的数组写入**：通过 `f2c::ido()` 生成内联 lambda 展开数组元素，已正确处理

生成代码中 `sub2show` 的关键部分：

```cpp
// COMMON /cmn2/ (24 bytes)
f2c::common_arr<f2c_integer, 2>& num2 = *reinterpret_cast<f2c::common_arr<f2c_integer, 2>*>(cmn2_ + 0);
f2c_integer& num3 = *reinterpret_cast<f2c_integer*>(cmn2_ + 16);

for (f2c_integer i = 1; i <= 2; i += 1) {
    f2c::write(6), i, f2c::ido(1, (2), [&](f2c_integer _f2c_fi) { return num2[(_f2c_fi - 1)]; }), num3;
}
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | common_name_clash_2 从 `⚠ 输出不一致` 移至 `✅ 已完成`；更新统计表 |
| `docs/spec/286-common-name-clash-2.md` | 新增：记录本次 PASS |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_name_clash_2
...
Phase 5: Compare — 1/1 PASS common_name_clash_2
```
