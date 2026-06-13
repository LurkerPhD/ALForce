# fix: unformatted_experiments — Unformatted sequential I/O record markers and default filename

## 问题描述

`test/unformatted_experiments.f` 测试 Fortran 无格式（unformatted）顺序 I/O 的多种场景：

1. 写入多个 REAL 值，再按 INTEGER 类型读回（二进制字节不变）
2. 写入字符串字面量，再按 CHARACTER*N 读回
3. 同一个记录（record）中只读部分数据，剩余字节被丢弃
4. `OPEN` 时省略 `FILE=`，依赖编译器默认文件名 `fort.<N>`
5. 混合 INTEGER*4 和 INTEGER*8 的无格式写入/读取

在原始生成 C++ 代码中，无格式写入使用 `fwrite` 写入裸字节，无格式读取使用 `fread` 读取裸字节。
Fortran 编译器（ifort/gfortran）会在每个顺序无格式记录前后写入 4 字节长度标记（record marker），
用于标识记录边界。当读取时未消费完一个记录的全部数据时，Fortran 会跳过剩余字节直接进入下一个记录。

缺少记录标记导致两个问题：

- 重打开文件后，字节位置无法对齐（每个 WRITE 产生一个记录，字节位置偏移）
- 局部读取（只读部分字节）后，下一个 READ 应当从下一记录开始，而不是从当前记录剩余字节继续

另外，`OPEN(1, form='unformatted', status='unknown')` 省略了 `FILE=`，
Fortran 编译器（ifort/gfortran）默认使用文件名 `fort.<N>`（N 为单元号）。
C++ runtime 未处理此情况，导致 `fopen("", ...)` 打开空文件名失败。

## 修改方案

### 1. 无格式顺序写入记录标记

在 `write_builder` 的每个无格式写操作前写入 4 字节占位标记（int32\_t = 0），
在析构函数中回填实际数据长度，并在数据尾部写入相同的长度标记。

文件格式：`[4 字节数据长度][数据][4 字节相同数据长度]`

- 直接访问（`rec_num != 0`）跳过标记写入，使用已有的 `_seek_to_record()` 定位
- 顺序访问（`rec_num == 0`）使用新 `_unformatted_begin_record()` 写入标记

### 2. 无格式顺序读取记录标记

在 `read_builder` 的每个无格式读取前先读取 4 字节头部标记获取数据长度，
在析构函数中检查已读取的字节数：
- 若已读取字节数 < 标记长度，则跳过剩余字节
- 读取尾部 4 字节结束标记

### 3. 默认文件名

在 `UnitManager::open_unit()` 中，当 `filename` 为空或 nullptr 时，
生成默认文件名 `fort.<N>`（N 为单元号），匹配 ifort/gfortran 的行为。

### 4. 添加记录状态字段

在 `UnitInfo` 中添加 `unformatted_rec_end` 字段，用于记录无格式写/读操作后的文件位置，
供后续操作进行记录边界判断。

## 变更文件

| 文件 | 说明 |
|------|------|
| `deepf2c/runtime/unit_manager.h` | 添加 `unformatted_rec_end` 字段；OPEN 时生成默认文件名 `fort.<N>` |
| `deepf2c/runtime/write.h` | 添加 `_unformatted_data_start` 字段和 `_unformatted_begin_record()` 方法；修改所有 `operator,` 中无格式分支为调用 `_unformatted_begin_record()`；修改析构函数写入记录标记 |
| `deepf2c/runtime/io.h` | 添加 `read_builder` 中的 `_unformatted_rec_data_size`、`_unformatted_rec_start_pos`、`_unformatted_rec_marker_read` 字段和 `_unformatted_read_marker()` 方法；修改无格式读取分支为调用 `_unformatted_read_marker()`；修改析构函数跳过剩余字节并读取结束标记 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean unformatted_experiments
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS unformatted_experiments
```

回归测试：

```
$ python3 run.py --int8 --real8 --clean open_recl_direct
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS open_recl_direct

$ python3 run.py --int8 --real8 --clean direct_io2
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS direct_io2
```
