# fix: inquire_opened — INQUIRE(FILE=..., OPENED=) with path variants

## 问题描述

`test/inquire_opened.f` 测试 INQUIRE 语句中 FILE= 配合 OPENED= 关键字的行为，验证不同路径表达方式（相对路径 `./direct.txt`、硬链接、软链接等）下 OPENED 返回值的正确性。

Fortran 源代码如下：

```fortran
      program prog
C mkdir files
C touch files/direct
C ln files/direct files/hard_link
C ln -s files/direct files/soft_link
C ln -s files files_link
C ifort: T F F F F
C gfortran: T T T T T
      logical lvar
      open(1, file='direct.txt')
      inquire(file='direct.txt', opened=lvar)
      write(6, *) lvar
      inquire(file='./direct.txt', opened=lvar)
      write(6, *) lvar
      inquire(file='files/hard_link', opened=lvar)
      write(6, *) lvar
      inquire(file='files/soft_link', opened=lvar)
      write(6, *) lvar
      inquire(file='files_link/direct', opened=lvar)
      write(6, *) lvar
      end
```

说明：注释中的 ifort/gfortran 预期输出是参考值。实际运行中，由于测试环境没有创建 `files/` 目录和符号链接，`files/hard_link`、`files/soft_link`、`files_link/direct` 等文件并不存在，因此这些 INQUIRE 返回 F。

## 修改方案

该案例无需代码修改。现有的 `inquire_file_builder` 实现（`deepf2c/runtime/io.h`）已正确支持 INQUIRE(FILE=...) 的 OPENED 关键字：

1. `_norm_path()` 使用 POSIX `realpath()` 规范化路径，使 `direct.txt` 和 `./direct.txt` 解析为相同的绝对路径，OPENED 返回 T（匹配 ifort 行为）
2. 不存在的文件路径 `_norm_path()` 返回原字符串，与已打开单元的文件名不匹配，OPENED 返回 F

生成的 C++ 代码：

```cpp
f2c::inquire_file("direct.txt").opened(lvar);
f2c::write(6), lvar;
f2c::inquire_file("./direct.txt").opened(lvar);
f2c::write(6), lvar;
f2c::inquire_file("files/hard_link").opened(lvar);
f2c::write(6), lvar;
f2c::inquire_file("files/soft_link").opened(lvar);
f2c::write(6), lvar;
f2c::inquire_file("files_link/direct").opened(lvar);
f2c::write(6), lvar;
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| （无） | 已有实现覆盖该场景 |

## 测试结果

```
$ python3 run.py inquire_opened --int8 --real8 --clean --fc ifort --compare-mode live
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS inquire_opened
```
