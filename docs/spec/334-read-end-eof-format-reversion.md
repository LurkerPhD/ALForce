# fix: read_end — READ with END= and format reversion on EOF

## 问题描述

`test/read_end.f` 测试 `READ(10, '(i1)')` 带有 `END=` 跳转的格式化读取。Fortran 代码向文件写入 "5"，然后使用格式 `(i1)` 读取两个变量 `num1, num2`。由于文件只有 "5"，读取 `num2` 时应触发 `END=10` 跳转，输出 "OK"。

生成的 C++ 原运行时无法正确处理此场景：

```
Fortran                        │ C++
-----------------------------------------------------------------
✓ OK                           │ ✗ FAILURE: end=10 expected
```

**根因**：格式 `(i1)` 只有一个格式说明（spec），但 READ 语句有两个数据项。格式化读路径中，当 `item_index` 超过 `n_specs` 时（格式说明用尽但仍有数据项），代码直接跳过第二个数据项，没有触发 EOF 检测。

Fortran 标准要求格式重算（format reversion）：当格式用尽但仍有数据项时，读取下一条记录并从头重新应用格式。如果下一条记录读取遇到 EOF，则应触发 `END=` 分支。

## 修改方案

### 修改: `deepf2c/runtime/io.h` — `read_builder::operator,(T& val)` 添加格式重算支持

在 `read_builder::operator,()` 的格式化读路径中，在已有 `item_index == 0` 时首次加载记录的逻辑之后，添加 `item_index >= n_specs` 时的格式重算逻辑：

```cpp
// Format reversion: if all format specs consumed but more items
// remain, read next record and reset to start of format
if (n_specs > 0 && item_index >= n_specs) {
    item_index = 0;
    _record_buf[0] = '\0';
    _record_offset = 0;
    if (rec_num != 0) {
        // Direct access: advance to next record
        rec_num++;
        _seek_to_record();
        // ... read recl bytes ...
    } else if (!fgets(_record_buf, sizeof(_record_buf), fp)) {
        end_of_file = feof(fp) != 0;
        // ... set iostat ...
        return *this;
    }
    // ... clearerr, strip newline, apply x_skip ...
}
```

该逻辑与首次加载记录的代码结构一致（从文件读取下一条记录），区别在于 `item_index` 归零以实现格式重算。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/io.h` | 在 `read_builder::operator,()` 中添加格式化读取的格式重算（format reversion）支持 |

## 测试结果

```
$ python3 run.py --run diff --fc ifort --clean read_end
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     3.8s
```
