# fix: open_action_readwrite_with_unknown_status — Fix OPEN with ACTION='READWRITE' and STATUS='UNKNOWN' on new files

## 问题描述

Fortran OPEN 语句同时指定 `ACTION='READWRITE'` 和 `STATUS='UNKNOWN'` 时，如果目标文件不存在，生成的 C++ 代码无法正确创建新文件。

### 错误表现

测试 `open_position_action.f` 的 Test 6 中：
```fortran
open(1, file='fable_tmp_rw_test',
&  form='formatted',
&  status='unknown',
&  action='readwrite')
write(1, '(a)') 'rw test')
rewind(1)
read(1, '(a)') line
write(6, '(a)') line
```

C++ 输出最后一行是 `first line`（保持上一次读取的值），而不是预期的 `rw test`。

### 错误原因

在 `runtime/unit_manager.h` 的 `open_unit()` 方法中，当 `ACTION='READWRITE'` 时，fopen mode 被硬编码为 `"r+"`：

```cpp
} else if (action_lower == "READWRITE") {
    mode = "r+";
}
```

但 `"r+"` 要求文件已存在。当 `STATUS='UNKNOWN'` 且文件不存在时，`fopen(filename, "r+")` 失败，导致 OPEN 静默失败。后续对 unit 1 的 WRITE/READ 操作均无法执行，`line` 变量保持上一次读取的值 (`"first line"`)，输出错误。

## 修改方案

在 `ACTION='READWRITE'` 的处理分支中，增加文件存在性检查：如果文件存在则用 `"r+"`，否则用 `"w+"`。

```cpp
} else if (action_lower == "READWRITE") {
    // r+ 要求文件存在; 如果文件不存在则使用 w+
    if (filename) {
        FILE* test_fp = fopen(filename, "r");
        if (test_fp) { fclose(test_fp); mode = "r+"; }
        else { mode = "w+"; }
    } else {
        mode = "w+";
    }
```

这与 `STATUS='UNKNOWN'` 分支中的文件存在性检查逻辑一致。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/unit_manager.h` | ACTION='READWRITE' 分支增加文件存在性检查 |

## 测试结果

```text
$ python3 run.py --int8 --real8 --clean open_position_action
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS open_position_action
...

Regression test (9 related OPEN tests):
$ python3 run.py --int8 --real8 --clean open_position_action open_action open_position open_status open_chain open_recl_direct open_replace open_write_read open_write_read_2
...
Phase 4: Run & compare (9 tests)
    [1/9] PASS open_position_action
    [2/9] PASS open_action
    [3/9] PASS open_position
    [4/9] PASS open_status
    [5/9] PASS open_chain
    [6/9] PASS open_recl_direct
    [7/9] PASS open_replace
    [8/9] PASS open_write_read
    [9/9] PASS open_write_read_2
...
Overall                   9          0          0          9
```

所有 9 个相关 OPEN 测试全部 PASS。
