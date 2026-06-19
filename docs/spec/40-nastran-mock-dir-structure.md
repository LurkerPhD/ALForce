# 40: NASTRAN mock directory structure test (multi_nastran_mock)

## 问题描述

新增测试验证管道对嵌套子目录结构（类似 NASTRAN 源码目录）的扫描和混合编译支持。

## 目录结构

```
tests/multi_nastran_mock/
├── CMakeLists.txt
├── f2c_convert.txt
├── src/main.f        (转换为 C++)
├── mis/setup.f       (保持 Fortran)
├── mds/solver.f      (保持 Fortran)
└── mds/display.f     (保持 Fortran)
```

所有 Fortran 文件通过 COMMON /mock/ 跨文件共享数据。main.f 中的 C++ 代码通过 extern "C" 调用各个子目录的 Fortran 子程序。

## 修复

修复 `f2c_diff.py` 中 subprocess 的 `text=True` 问题：当 ifort 可执行文件输出含非 UTF-8 字节时，`text=True` 会抛出 `UnicodeDecodeError`。改为二进制捕获后手动以 `errors='replace'` 解码。

## 修改文件

- `tests/multi_nastran_mock/` — 新测试套件（4 个 .f 文件、CMakeLists.txt、f2c_convert.txt）
- `tests/cmake/f2c_diff.py` — 修复 subprocess text mode 编码错误
