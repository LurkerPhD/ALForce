# fix: open_status — OPEN STATUS specifiers comprehensive fix

## 问题描述

`test/open_status.f` 测试 Fortran `OPEN` 语句的各种 `STATUS=` 说明符（SCRATCH、OLD、NEW、UNKNOWN、DELETE on CLOSE）。C++ 转换后输出与 ifort 基准不一致，存在两个问题：

1. **CLOSE with STATUS='DELETE' 大小写敏感**：Fortran 源码写的是 `close(1, status='delete')`，但 `close_builder` 将 "delete" 小写字符串传给 `close_unit()`，而 `close_unit()` 中比较时使用 `strcmp(del_status, "DELETE")` 区分大小写，导致匹配失败、文件未删除。后续 `OPEN(..., STATUS='OLD')` 发现文件仍存在，IOSTAT=0（应返回错误码 29）。

2. **STATUS='NEW' IOSTAT 错误码不匹配 ifort**：当 STATUS='NEW' 但文件已存在时，`open_builder` 析构函数分配 IOSTAT=17，而 ifort 返回的是 IOSTAT=10。

## 修改方案

### 修改1: `deepf2c/runtime/unit_manager.h` —  CLOSE 的 DELETE 状态比较改为大小写不敏感

将 `close_unit()` 中的：
```cpp
(del_status && strcmp(del_status, "DELETE") == 0)
```
改为：
```cpp
(del_status && strcasecmp(del_status, "DELETE") == 0)
```

`strcasecmp` 已在 `open_unit()` 中广泛使用，兼容所有平台。

### 修改2: `deepf2c/runtime/io.h` —  修正 STATUS='NEW' 的 IOSTAT 错误码

将 `open_builder` 析构函数中的：
```cpp
if (_s == "NEW") iostat_ptr_.assign(17);        // file exists
```
改为：
```cpp
if (_s == "NEW") iostat_ptr_.assign(10);        // file exists (ifort: 10)
```

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/runtime/unit_manager.h` | CLOSE 的 DELETE 状态比较改为大小写不敏感 |
| `deepf2c/runtime/io.h` | STATUS='NEW' IOSTAT 错误码从 17 改为 10（匹配 ifort） |

## 测试结果

```
$ python3 run.py --run diff --int8 --real8 --clean open_status
Phase 4: Run & compare (1 tests)
    [1/4] PASS open_status
```

同时验证相关 OPEN/CLOSE 测试未回退：
```
$ python3 run.py --int8 --real8 --clean open_replace open_chain open_write_read open_write_read_2
Phase 4: Run & compare (4 tests)
    [1/4] PASS open_replace
    [2/4] PASS open_chain
    [3/4] PASS open_write_read
    [4/4] PASS open_write_read_2
```
