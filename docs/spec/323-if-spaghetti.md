# fix: if-spaghetti — Arithmetic IF with label spaghetti (goto chains, forward references)

## 问题描述

`test/if_spaghetti.f` 包含算术 IF 语句与标签跳转的"意大利面条"式代码：

```fortran
program prog
  do i=1,3
    do j=1,2
      if (i-2) 11, 12, 13
10    if (i .eq. j) goto 14
      write(6, *) 'i != j'
      goto 14
11    write(6, *) 'label 11'
      goto 10
12    write(6, *) 'label 12'
      goto 10
13    write(6, *) 'label 13'
      goto 10
14    continue
    enddo
  enddo
end
```

此测试用例混合了以下特性：
- 算术 IF (`if (i-2) 11, 12, 13`)
- 逻辑 IF 中包含 GOTO
- 标签前向引用（label 10 在使用后才定义）
- 标签后的 GOTO 链（label 11/12/13 → label 10 → label 14）

## 修改方案

此测试无需额外代码修改。算术 IF 的代码生成已在 #322 (arithmetic-if-codegen) 中实现。本测试验证该实现在更复杂场景下的正确性：

1. **算术 IF 代码生成** — spec 322 的 `_emit_arithmetic_if` 方法生成临时变量和三路 `goto` 分支
2. **GOTO 代码生成** — 已支持的 `goto label` 语句
3. **前向标签引用** — C++ 允许标签前向引用，无需特殊处理

生成的 C++ 代码正确地将算术 IF 转换为：
```cpp
{
    f2c_integer _f2c_artmp = (i - 2);
    if (_f2c_artmp < 0) goto label_11;
    if (_f2c_artmp == 0) goto label_12;
    goto label_13;
}
```

## 测试结果

```text
$ python3 run.py --fc ifort --int8 --real8 --clean if_spaghetti
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS if_spaghetti
...

$ python3 run.py --fc gfortran --int8 --real8 --clean if_spaghetti
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS if_spaghetti
...
```

双编译器 PASS。
