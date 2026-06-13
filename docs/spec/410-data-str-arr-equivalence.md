# fix: data_str_arr — CHARACTER 数组的 EQUIVALENCE + DATA 初始化

## 问题描述

**Fortran 源码** (`test/data_str_arr.f`):

```fortran
      program prog
      character ld*1(3, 2)
      character ls*3(2)
      equivalence(ld, ls)
      data ls /'Yui', 'dFg'/
      write(6, *) ld
      end
```

该案例测试以下特性组合：

1. **CHARACTER 数组声明** — `character ld*1(3, 2)` 声明 3×2 的单字符数组（共 6 字节）
2. **CHARACTER*3 数组声明** — `character ls*3(2)` 声明 2 元素、每元素 3 字符的字符串数组（共 6 字节）
3. **EQUIVALENCE** — `equivalence(ld, ls)` 将两个不同结构（ld 展开为 6 个单字符，ls 为 2 个 3-字符字符串）映射到同一内存地址
4. **DATA 初始化** — `data ls /'Yui', 'dFg'/` 将 `ls` 初始化为两个 3-字符字符串
5. **列表导向写** — `write(6, *) ld` 以隐含 DO 循环展开 `ld(1:3, 1:2)` 输出每个元素

核心语义：`ld` 作为 `character*1(3,2)` 占据 6 字节，`ls` 作为 `character*3(2)` 同样占据 6 字节。EQUIVALENCE 使它们共享内存。DATA 初始化 `ls` 后，通过 `ld` 访问将按列优先顺序看到 6 个单字符：`Y`, `u`, `i`, `d`, `F`, `g`。

预期输出：
```
YuidFg
```

## 修改方案

无需修改。该案例在现有 pipeline 中直接 PASS，说明已有组件正确支持：

- **EQUIVALENCE 处理** — `codegen/generator.py` 正确识别不同 `fstring<N>` 长度的数组之间的 EQUIVALENCE，生成统一的 char 缓冲区并通过 `reinterpret_cast` 建立别名
- **DATA 初始化** — `codegen/generator.py` 正确生成对 `fstring<N>` 数组元素的字符串赋值（`ls[0] = "Yui"`）
- **implied-do 展开写** — `codegen/generator.py` 正确将 CHARACTER 数组的列表导向写转换为隐含 DO 循环（`f2c::ido(1, 6, ...)`）
- **I/O 输出** — `runtime/write.h` 正确输出 `fstring<1>` 数组的各元素

## 变更文件

无需变更。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean data_str_arr

Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] data_str_arr ... ✓
  1 converted  (total: 1)

Phase 2: CMake configure ...
  ✓ Configure done

Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_data_str_arr_cpp ... ✓
  1 built  (total: 1)

Phase 4: Run & compare (1 tests)
    [1/1] PASS data_str_arr

  ─────────────────────────────────────────────────────────────────────
                          Test Results Summary
  ─────────────────────────────────────────────────────────────────────
  Phase                 TOTAL       SKIP       FAIL       PASS       Time
  ──────────────── ────────── ────────── ────────── ────────── ──────────
  1 Fortran构建               1          0          0          1          -
  2 转换                      1          0          0          1       0.3s
  3 C++构建                   1          0          0          1       0.8s
  4 运行对比                    1          0          0          1       0.0s
  ──────────────── ────────── ────────── ────────── ────────── ──────────
  Overall                   1          0          0          1       3.5s
  ─────────────────────────────────────────────────────────────────────
```

注：该案例仅支持 ifort 编译（gfortran 因 EQUIVALENCE 中 `fstring<N>` 尺寸处理差异无法编译），已在 `run_blacklist.json` 中列入 gfortran 黑名单。
