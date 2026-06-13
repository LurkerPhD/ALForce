# fix: open_recl_direct — 修复格式化直接访问写时重复 seek 问题

## 问题描述

`test/open_recl_direct.f` 测试直接访问 I/O（Direct Access）功能，包含：
- 无格式直接访问（unformatted direct access）读写整数
- 格式化直接访问（formatted direct access）读写整数+浮点数

转换后的 C++ 在无格式部分输出正确（`111  222  333  444`），但格式化直接访问的读取结果不对，预期 `200  2.71` 但输出 `0  0.00`。

**调试分析**：检查生成文件 `fable_tmp_direct_fmt` 的十六进制内容发现，记录中只写入了浮点数 `3.14`，整数 `100` 丢失了。问题出在 `write_builder::operator,` 的格式化写入路径中：对于每个通过 `,` 运算符传入的值，都会调用 `_seek_to_record()` 重新定位到记录起始位置。由于第一个值 `100` 写入后第二个值 `3.14` 又 seek 回同一位置写入，导致第一个值被覆盖。

## 修改方案

在 `write_builder` 中添加 `direct_seek_done` 标志位，在格式化直接访问的写入路径中仅在第一个值之前 seek 一次，后续值沿用当前位置写入。

### 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | 添加 `direct_seek_done` 标志位；修改 `operator,` 格式化路径仅在 `!direct_seek_done` 时 seek |

### 详细修改

1. 在 `write_builder` 结构体中添加成员变量 `bool direct_seek_done = false;`
2. 在 `operator,` 的 `else if (fmt)` 分支中，将 `if (rec_num != 0) _seek_to_record();` 改为 `if (rec_num != 0 && !direct_seek_done) { _seek_to_record(); direct_seek_done = true; }`
3. 对 `operator,` 的两个重载（T 和 `const char (&)[N]`）均做相同修改

## 测试结果

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean open_recl_direct
...
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_open_recl_direct_cpp ... ✓

Phase 4: Run & compare (1 tests)
    [1/1] PASS open_recl_direct
```

同时验证了已有的直接访问测试 `direct_io1` 和 `direct_io2` 不受影响：

```bash
$ python3 run.py --fc ifort --int8 --real8 --clean direct_io1 direct_io2
...
Phase 4: Run & compare (2 tests)
    [1/2] PASS direct_io1
    [2/2] PASS direct_io2
```

PASS
