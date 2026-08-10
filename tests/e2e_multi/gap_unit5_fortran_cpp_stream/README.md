# gap_unit5_fortran_cpp_stream

## 复现的 gap

Fortran 主程序 `OPEN(5, FILE='data.txt')` 后：
1. 被转换的 C++ 子程序 `READER` 执行 `READ(5,'(A80)')`（通过 f2c UnitManager）
2. Fortran 主程序再次 `READ(5,'(A80)')`

## 为什么需要多文件

跨语言交互：Fortran 主程序（不转换）与 C++ 转换的子程序共享 unit 5，但
C++ 侧读取走 f2c 独立 FILE*（`_sync_fortran_stdin` adopt 后重新 fopen，
偏移从 0 起），gfortran runtime 的 unit 5 流偏移不被推进 → 主程序
`READ(5)` 读到文件开头的内容（重复第 1 行）。

## 生产来源

NASTRAN-95 mixed build，ffhelp 周期，DIFF D01-04-1A：
- `ffread.f`（转 C++）读 unit 5 时用 f2c 独立流
- INPUT 模块（Fortran）随后 `READ (NIN,3001)` 读 ENDDATA 后的参数，
  gfortran 流仍停在文件开头 → "Bad value during integer read" → 输出截断

## 预期行为

- Fortran 版：`READER` 读 line1，主程序读 line2 → `PASS`
- C++ 版：`READER`（独立流）读 line1，主程序（gfortran 流停在 0）读 line1 → `FAIL`

修复方向（供 TDD 参考，禁止直接改 src/）：`_sync_fortran_stdin` adopt
文件后，需与 gfortran runtime 的 unit 5 流**共享偏移**（而非重新 fopen
从 0 开始），或让后续 gfortran READ(5) 能感知 C++ 已消费的记录。
