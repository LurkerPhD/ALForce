# fix: common_name_clash_3 — Same variable name in different COMMON blocks with goto/if flow

## 问题描述

测试 `test/common_name_clash_3.f` 中变量 `num2` 同时出现在两个 COMMON 块中，但类型不同：

- `/cmn1/` 中 `num2` 是标量（`num1, num2`）
- `/cmn2/` 中 `num2(2)` 是数组（`num2(2), num3`）

且 `sub2show` 包含 `if`/`goto` 控制流和 DO 循环：

```fortran
      subroutine sub2show
      common /cmn2/ num2(2), num3
      j = 0
   10 continue
      if (j .eq. 1) goto 20
      j = j + 1
      do i=1,2
        write(6, *) j, i, num2, num3
      enddo
      do i=3,4
        write(6, *) j, i, num2, num3
      enddo
   20 continue
      end
```

预期输出：
```
12                    34
                     1                     1                    56
                    78                    90
                     1                     2                    56
                    78                    90
                     1                     3                    56
                    78                    90
                     1                     4                    56
                    78                    90
```

## 修改方案

无需代码修改。现有实现已正确处理同名变量在不同 COMMON 块中的同名冲突：

1. **COMMON 块变量按子程序局部引用**：每个子程序在入口处通过 `reinterpret_cast` 从 COMMON 块存储偏移获取局部引用，`num2` 在 `sub1*` 中是标量引用，在 `sub2*` 中是 `common_arr` 引用，互不干扰
2. **GOTO 标签和 DO 循环**：标签 `10`/`20` 和 `goto` 控制流已由现有代码生成器正确处理
3. **数组写入**：`f2c::ido()` 内联 lambda 展开数组元素，与 `common_name_clash_2` 一致

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | common_name_clash_3 从 `⚠ 输出不一致` 移至 `✅ 已完成`；更新统计表 |
| `docs/spec/287-common-name-clash-3.md` | 新增：记录本次 PASS |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_name_clash_3
...
Phase 5: Compare — 1/1 PASS common_name_clash_3
```
