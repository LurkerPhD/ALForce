# fix: read_end_err — READ with END= and ERR= specifiers via format reversion + read_error flag

## 问题描述

`test/read_end_err.f` 测试带有 `END=` 和 `ERR=` 跳转的格式化读取。Fortran 代码向文件写入 "5"，然后使用格式 `(i1)` 读取两个变量 `num1, num2`：

```fortran
      program prog
      open(10, file='fable_tmp_d41cda96', status='unknown')
      write(10, '(i1)') 5
      close(10)
      open(10, file='fable_tmp_d41cda96')
      read(10, '(i1)', end=10, err=20) num1, num2
      write(6, '(a)') 'FAILURE: end=10 expected'
      goto 20
10    write(6, '(a)') 'OK'
20    continue
      end
```

文件只有一个记录 "5"。格式 `(i1)` 只有一个格式说明，但 READ 有两个数据项：
1. `num1` 成功读取 "5"
2. `num2` 触发格式重算（format reversion），读取下一条记录 → EOF → 触发 `END=10`

预期输出：`OK`

## 已有修复

该案例由两个已有修复联合解决：

1. **格式重算（spec 334）**：`read_builder::operator,()` 中格式说明用尽且仍有数据项时，读取下一条记录并重置 `item_index = 0`。若 EOF 则设置 `end_of_file` 标志，触发 `END=` 跳转。

2. **`read_error` 标志（spec 17）**：`read_builder` 新增 `bool read_error` 成员，在 `fscanf` 返回 0（格式不匹配）时设置。通过 `ok()` 访问器配合块模式生成 `if (!_f2c_rd.ok()) goto label_10;`，处理 `ERR=` 跳转。

两个机制共同作用：格式重算处理 `num2` 读取时的 EOF → `END=10` 分支被正确触发；若为格式错误则 `read_error` 标记 → `ERR=20` 分支。

## 变更文件

无代码变更。本案例由已有修复（spec 17 + spec 334）覆盖。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean --compare-mode live read_end_err
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     4.2s
```
