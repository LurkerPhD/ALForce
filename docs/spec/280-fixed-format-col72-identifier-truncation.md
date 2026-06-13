# fix: common_blockdata_multifile — Fixed-format column-72 identifier truncation

## 问题描述

`test/common_blockdata_multifile.f` 包含一个 Fortran 固定格式源文件，其中第 29 行的 WRITE 语句长度 74 字符，`max_iter` 变量名在列 73-74，超出固定格式的列 72 限制：

```fortran
      subroutine cpp_read_config()
      common /config/ mode, tolerance, max_iter
      integer mode, max_iter
      real tolerance
c     If C++ side, must match BLOCK DATA initialization
      write(6, '(a,i3,e12.4,i5)') 'C++ reads: ', mode, tolerance, max_iter
      mode = 3
      end
```

在固定格式 Fortran 中，列 73+ 被忽略。因此编译器看到的 WRITE 语句引用的是 `max_it`（前 6 个字符），而非声明中的 `max_iter`。`max_it` 是一个独立的隐式类型变量（整数，初始化为 0）。子程序 `f_read_config` 的 WRITE 语句长度为 71 字符，`max_iter` 完整保留，因此正确引用 COMMON 变量。

该案例原本标记为 `⚠ 输出不一致 (DIFF)`，但 deepf2c 的预处理步骤 (`step2_preproc.py`) 已经正确地在列 72 处截断，解析器产生 `max_it` 标识符，代码生成器为其生成局部变量并初始化为 0，与 ifort 行为一致。

## 测试结果

```
$ python3 run.py --int8 --real8 --clean common_blockdata_multifile
Phase 5: Compare ... PASS common_blockdata_multifile

$ python3 run.py --fc gfortran --int8 --real8 --compare-mode live common_blockdata_multifile
Phase 5: Compare ... PASS common_blockdata_multifile
```
