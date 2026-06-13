# fix: read_unformatted_str_arr — CHARACTER*1 数组非格式化读写 + EQUIVALENCE

## 问题描述

**Fortran 源码** (`test/read_unformatted_str_arr.f`):

```fortran
      program prog
      character ld*1(8)
      character ls*8
      equivalence (ls, ld)
      open(10, file='fable_tmp_8f819c56', status='unknown',
     &  form='unformatted')
      ls = 'AbcDefGh'
      write(10) ld
      close(10)
      ls = ' '
      open(11, file='fable_tmp_8f819c56', status='old',
     &  form='unformatted')
      read(11) ld
      close(11)
      if (ls .ne. 'AbcDefGh') then
        write(6, *) 'ld: [', ld, ']'
        write(6, *) 'ls: [', ls, ']'
        stop 'ERROR'
      endif
      write(6, '(a)') 'OK'
      end
```

该案例测试以下特性组合：

1. **CHARACTER*1 数组** — `character ld*1(8)` 声明一个 8 元素的单字符数组
2. **CHARACTER*8** — `character ls*8` 声明一个长度为 8 的字符串
3. **EQUIVALENCE** — `equivalence (ls, ld)` 将 `ls` 和 `ld` 映射到同一内存地址
4. **非格式化 WRITE** — `write(10) ld` 将 CHARACTER*1 数组作为单条记录写入
5. **非格式化 READ** — `read(11) ld` 将数据读回同一数组
6. **跨 EQUIVALENCE 验证** — 通过 `ls` 别名验证数据完整性

核心语义：Fortran 中 CHARACTER*1 数组在非格式化 I/O 中作为连续字节块写入/读取。通过 EQUIVALENCE 与 CHARACTER*N 字符串共享内存后，写入/读取数组等价于写入/读取字符串。

预期输出：
```
OK
```

## 修改方案

无需修改。该案例在现有 pipeline 中直接 PASS，说明已有组件正确支持：

- **非格式化 I/O** — `runtime/io.h` 和 `runtime/write.h` 中的 `unformatted()` 模式正确处理 CHARACTER*1 数组的连续写入/读取
- **EQUIVALENCE 生成** — `codegen/generator.py` 正确生成 `reinterpret_cast` 别名，使 `ld[8]` 和 `ls` 共享同一缓冲区
- **CHARACTER*1 数组的 implied-do 输出** — `f2c::ido()` 与字符格式化输出配合正确

## 变更文件

无需变更。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean read_unformatted_str_arr

DeepF2C Test Runner
Tests: 1
Pipeline: run_pipeline.py  |  FC: ifort  |  CC: g++
Mode: diff

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] read_unformatted_str_arr ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_read_unformatted_str_arr_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS read_unformatted_str_arr
```

存量用例回归测试未受影响。
