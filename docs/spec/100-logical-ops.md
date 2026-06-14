# logical_ops — Fortran 逻辑运算符转换与输出

## 问题描述

测试用例 `test/logical_ops.f` 在输出对比时出现不一致。Fortran 代码如下：

```fortran
      program prog
      logical l1, l2, l3
      do i=0,1
        l1 = i .ne. 0
        do j=0,1
          l2 = j .ne. 0
          do k=0,1
            l3 = k .ne. 0
            write(6, *)
     &        .not. l1,
     &        l1 .and. l2,
     &        l1 .or. l2,
     &        l1 .eqv. l2,
     &        l1 .neqv. l2,
     &        .not. l1 .and. l2,
     &        .not. l1 .or. l2,
     &        (l1 .and. l2) .or. l3,
     &        l1 .or. (l2 .and. l3)
          enddo
        enddo
      enddo
      end
```

该案例遍历 i/j/k 的三重循环，输出所有组合下逻辑运算符的结果。Fortran 逻辑运算符映射关系：

| Fortran | C++ | 语义 |
|---------|-----|------|
| `.not.` | `!` | 逻辑非 |
| `.and.` | `&&` | 逻辑与 |
| `.or.` | `\|\|` | 逻辑或 |
| `.eqv.` | `==` | 逻辑等价 |
| `.neqv.` | `!=` | 逻辑不等价 |

## 修改内容

无需修改代码。逻辑运算符的转换已在 `deepf2c/parser/parser.py` 和 `deepf2c/codegen/generator.py` 中正确实现，包括：

1. `.not.` 前缀运算符的 Pratt 解析器处理
2. `.and.` / `.or.` / `.eqv.` / `.neqv.` 二元运算符的优先级别表正确配置
3. I/O 列表表达式中 `.eqv.` / `.neqv.` 运算符的还原解析（此前在 `logical_eqv_neqv` 案例中已修复）

## 生成代码效果

```cpp
// Generated C++ for the write statement:
f2c::write(6), !(l1), (l1 && l2), (l1 || l2), f2c_logical(l1 == l2),
    f2c_logical(l1 != l2), (!(l1) && l2), (!(l1) || l2),
    ((l1 && l2) || l3), (l1 || (l2 && l3));
```

其中：
- `.eqv.` 通过 `f2c_logical(l1 == l2)` 实现（逻辑值相等）
- `.neqv.` 通过 `f2c_logical(l1 != l2)` 实现（逻辑值不等）

## 状态

- ✅ `logical_ops` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
