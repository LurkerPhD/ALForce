# fix: call_subroutine_stmt_2 — 交替返回标签（Alternate Return）多标签链式调用支持

## 问题描述

`test/call_subroutine_stmt_2.f` 中，主程序通过 `CALL RANK` 传递了多个交替返回标签（`*8, *900, j, *1000`），其中混入了普通逻辑变量参数。子程序 `RANK` 内部根据 `N` 的值通过 `RETURN 1` / `RETURN 2` / `RETURN 3` 选择不同的返回路径：

```fortran
program prog
    logical test_var, j
    test_var = .true.
    n = 2
    j = .false.
    CALL RANK ( N, *8, *900, j, *1000)
    goto 900
    WRITE (*,*) 'OK - Normal Return'
    STOP
8     WRITE (*,*) 'Minor - 1st alternate return'
    STOP
900   WRITE (*,*) 'Major - 2nd alternate return'
    N=3
    CALL RANK ( N, *8, *900, j, *1000)
    STOP
1000  WRITE (*,*) 'Most - 3nd alternate return'
    STOP
end

SUBROUTINE RANK ( N, *, *, i, *)
    logical i
    integer return_code
    IF ( N .EQ. 0 ) RETURN
    IF ( N .EQ. 1 ) RETURN 1
    IF ( N .EQ. 2 ) return_code = 25
    IF ( N .EQ. 2 ) RETURN 2
    RETURN 3
end
```

预期输出（ifort）：
```
Major - 2nd alternate return
 Most - 3nd alternate return
```

该案例涉及以下关键特性：
- 子程序参数中包含多个交替返回标签（`*` 占位符）
- 交替返回标签与普通参数（`logical i`）混用
- `RETURN 1` / `RETURN 2` / `RETURN 3` 多级返回选择
- 两次调用子程序，分别触发不同的返回路径

## 修改方案

经测试，现有代码已正确支持该场景。`deepf2c/codegen/generator.py` 中的交替返回处理逻辑将 `*` 参数自动转换为 `int*` 类型的 `_ret_label_N` 参数，调用处生成 `int` 变量并通过 `goto` 跳转到对应标签。

生成的 C++ 代码结构：
```cpp
// 调用处：为每个 * 参数生成 int 变量，调用后检查
{
    int _alt_ret_0_0 = 0;
    int _alt_ret_1_1 = 0;
    int _alt_ret_2_2 = 0;
    F2C_ABI_PROC(rank)(&n, &_alt_ret_0_0, &_alt_ret_1_1, &j, &_alt_ret_2_2);
    if (_alt_ret_0_0) goto label_8;
    if (_alt_ret_1_1) goto label_900;
    if (_alt_ret_2_2) goto label_1000;
}

// 子程序内部：通过 RETURN N 设置对应标签
void F2C_ABI_PROC(rank)(void* _p_N, int* _ret_label_1, int* _ret_label_2, void* _p_i, int* _ret_label_3) {
    if (f2c_logical(n == 1)) {
        *_ret_label_1 = 1;
        return;
    }
    if (f2c_logical(n == 2)) {
        *_ret_label_2 = 2;
        return;
    }
    *_ret_label_3 = 3;
    return;
}
```

无需对现有代码做任何修改。已有实现：
- 交替返回参数自动映射为 `int*` 回调标签
- `*` 参数和普通参数混排正确处理
- 链式 `if (_alt_ret_N) goto label_X` 实现多标签选择

## 变更文件

| 文件 | 变更 |
|------|------|
| `PROGRESS.md` | `call_subroutine_stmt_2` 从 `⚠ 输出不一致` 移至 `✅ 已完成`，更新统计表 |
| `docs/spec/283-call-subroutine-stmt-2.md` | 新增本文档 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean call_subroutine_stmt_2
Phase 5: Compare ... PASS call_subroutine_stmt_2
```
