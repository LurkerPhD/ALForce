# gap_fortran_open_cpp_write

混合构建单元归属 gap（MYSTRAN `EIG_LANCZOS_ARPACK_ADAPTIVE` F06/ERR 模式）。

## 跨文件关系

- `main.f`（Fortran 驱动）：`OPEN(UNIT=7, FILE='out.txt', STATUS='REPLACE')`，
  先写一行 `PLACEHOLDER` 哨兵，再调用 `WRITER`，回卷后读回第一行做自检。
- `writer.f`（被 alforce 转换）：`WRITE(7,'(A)') 'HELLO FROM C++'` 写到单元 7。
- `f2c_convert.txt`：只转换 `writer.f`，`main.f` 保持 Fortran —— 复现 MYSTRAN 的
  混合构建（Fortran main + C++ stem）。

## 为什么需要多文件 + 哨兵

单元 7 由 **Fortran 侧** `OPEN`（gfortran 运行时管理连接）。转换为 C++ 的 `WRITER`
执行 `f2c::write(7, ...)` 时，C++ `UnitManager::get_fp(7)` 在 `units_` 中找不到该单元
（它只与 gfortran 运行时同步单元 5/6），返回 `nullptr`，`write_builder` 对 `nullptr`
静默丢弃记录（`if (!fp) return;`）。纯 Fortran 版写成功，混合版写入丢失。

**哨兵的必要性**：测试框架（`f2c_diff.py`）先运行 Fortran 参考 exe、再运行 C++ exe，
两者 cwd 相同（build 根）。若 main.f 不先写哨兵，Fortran exe 留下的 `out.txt` 内容会
掩盖 C++ 写入失败（C++ 版 READ 到 Fortran exe 写的内容 → 假 PASS）。`STATUS='REPLACE'`
截断残留 + `PLACEHOLDER` 哨兵确保：C++ WRITE 成功 → 读到 `HELLO FROM C++` → PASS；
C++ WRITE 被丢弃 → 读到 `PLACEHOLDER` → FAIL。

MYSTRAN 生产中同样的机制：`EIG_LANCZOS_ARPACK_ADAPTIVE.f90` 的
`WRITE(F06,1033)`（ADAPTIVE ONE-SIDED SEARCH 信息块）、`WRITE(F06,1040)`、
`WRITE(ERR/F06,9776)`（ERROR 9776）全部静默丢失，导致
`EB-GUYAN-03-LANCZOS.DAT` 基准 6 行 DIFF（F06 在 LINK 4 BEGIN 后无任何输出）。
