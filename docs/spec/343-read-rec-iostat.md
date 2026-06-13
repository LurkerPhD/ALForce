# fix: read_rec_iostat — READ with IOSTAT/ERR/END on unopened units

## 问题描述

`test/read_rec_iostat.f` 测试了在未打开的文件单元上进行 READ 操作，使用 IOSTAT、ERR、END 说明符的场景：

```fortran
open(15,file="test.txt")

! 直接访问读取未打开的单元
read(11, rec=21, iostat=ios, err=15) num
10 continue
  print*, 'file 12 end at 10, ios=', ios
15 continue
  print*, 'file 12 err at 15, ios=', ios

! 顺序读取未打开的单元
read(12, iostat=ios, err=25, end=20) num
20 continue
  print*, 'file 12 end at 20, ios=', ios
25 continue
  print*, 'file 12 err at 25, ios=', ios
```

预期行为：读取未打开的文件单元应触发 ERR 分支（不是 END 分支），并返回正的 iostat 错误码。

实际行为：C++ 运行时将顺序读取未打开单元误判为 EOF 条件（`end_of_file = true`），导致 END 分支被触发而非 ERR 分支，且 iostat 返回 -1（EOF 码）而非正的错误码。同时直接访问返回的 iostat=5001 也与 ifort 的 37 不匹配。

## 修改方案

在 `deepf2c/runtime/io.h` 的 `read_builder` 中两处修改：

1. **`operator,()` 中的 `!fp` 处理**：对于未打开单元的读取，始终设置 `read_error = true`，不再区分顺序/直接访问设置 `end_of_file`。这样 `ok()` 返回 false，ERR 分支被触发。

2. **析构函数中的 iostat 赋值**：对未打开单元使用编译器相关的错误码：
   - ifort: 直接访问返回 37，顺序访问返回 29
   - gfortran（后备）: 直接访问返回 5001，顺序访问返回 -1

3. **`_consume_record()` 中 `!fp` 处理**：一致性地设为错误而非 EOF。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/io.h` | 修改 `operator,()` 标量/数组重载、`_consume_record()`、析构函数中未打开单元的处理逻辑 |
| `PROGRESS.md` | 更新统计数据 + 标记 read_rec_iostat 为 PASS |
| `docs/spec/343-read-rec-iostat.md` | 新增本文件 |

## 测试结果

```
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] read_rec_iostat ... ✓
Phase 2: CMake configure ...
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_read_rec_iostat_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS read_rec_iostat
```

回归测试（相关 iostat 测试全部通过）：
```
[1/4] PASS read_iostat_end_err_1
[2/4] PASS read_iostat_end_err_2
[3/4] PASS write_iostat
[4/4] PASS read_iostat_from_file
```
