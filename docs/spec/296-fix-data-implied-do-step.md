# fix: data implied-do step — DATA implied-DO uses hardcoded step=1

## 问题描述

`test/data_29.f`:

```fortran
program prog
dimension nums(4)
data (nums(i), i=1,4,2) /12,34/
data (nums(i), i=2,4,2) /56,78/
write(6, '(4i3)') nums
end
```

生成的 C++ 代码中，DATA implied-DO 循环使用了硬编码的步长 `+= 1`，忽略 Fortran 源码中指定的步长 `2`。

错误输出：
```
12 56 78  0
```

预期输出：
```
12 56 34 78
```

## 修改方案

在 `deepf2c/codegen/generator.py` 的 `_emit_data_single_implied_do` 方法中：

1. 读取 `ido.get("step")` 获取 implied-DO 的步长
2. 单值分支（`len(values) == 1`）：循环增量使用 `{var} += {step_inc}` 替代旧的 `{var} += 1{step_str}` 拼接方式
3. 多值分支（`else`）：`_di_{var}` 的递增从 `+= 1` 改为 `+= {step_inc}`
4. 清理废弃的 `step_str` 变量

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_emit_data_single_implied_do`: 使用 `step_inc` 替代硬编码的 `1` |

## 测试结果

```
$ python3 run.py --run diff data_29 --fc ifort --int8 --real8 --clean
    [1/1] PASS data_29

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.3s
3 Convert                1       1       0       0       0     0.4s
4 C++ Build              1       1       0       0       0     0.9s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     3.8s
```
