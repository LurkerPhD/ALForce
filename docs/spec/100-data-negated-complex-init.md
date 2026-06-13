# fix: data_18 — DATA 语句中取负的复常量解析修复

## 问题描述

`test/data_18.f` 中 Fortran 代码包含取负的复常量 DATA 初始化：

```fortran
program prog
complex cnums(2)
data cnums /-(1,-2),+(-1,2)/
write(6, *) cnums
end
```

期望输出两个 `(-1, 2)`，但 C++ 输出为 `(1, -2) (-1, 2)`，即第一个元素 `-(1,-2)` 的取负被丢弃。

## 修改方案

`deepf2c/parser/parser.py` 中 DATA 语句的值解析部分，原先的 `-` 运算符处理分支（lines 2305-2316）仅处理了简单数值字面量的取负（如 `-0.49`），当 `-` 后紧跟 `(` 时，`-` 被消费但未应用，导致复常量 `(1, -2)` 被直接使用而非取负。

修复：在该分支中增加对 `(`（复常量）的处理。当 `-` 后跟 `(` 时，解析复常量并对实部和虚部分别取负。

## 变更文件

| 文件 | 说明 |
|------|------|
| `deepf2c/parser/parser.py` | `-` 运算符处理分支增加 `(` 复常量取负逻辑 |
| `PROGRESS.md` | data_18 从黑名单移至已完成，更新统计 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean data_18
  ...
  Phase 4: Run & compare (1 tests)
      [1/1] PASS data_18
```

回归测试：data_01 ~ data_10 全部 PASS。
