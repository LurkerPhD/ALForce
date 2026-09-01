# gap_arpack_lanczos_mij

复现 MYSTRAN 生产 deck `103_one_subcase.bdf`(LANCZOS 模态分析)的 2-diff 失败:
`ARPACK_LANCZOS_EIG.f`(MYSTRAN 内嵌 ARPACK)转成 C++ 后,特征向量的最后几位
ULP 与 gfortran 原版不同,导致广义质量矩阵非对角项(理论为 0,数值 ~1e-16)
的最大值 MAXMIJ 及其位置(MIJ_ROW/MIJ_COL)改变。

## 失败现象(生产)

- 纯 Fortran:MAXMIJ = -5.3E-16,MIJ_ROW=3,MIJ_COL=2
- 混合版(ARPACK_LANCZOS_EIG 转 cpp):MAXMIJ = -6.2E-16,MIJ_ROW=2,MIJ_COL=1
- 特征值本身完全一致(求解正确),差异只在 ULP 级噪声指标。

## 案例结构

- `driver.f` — 构造 30×30 确定性对称矩阵,直接调用 module
  `ARPACK_LANCZOS_EIG` 的 `dsaupd`/`dseupd`(MYSTRAN 修改版签名,
  带 `nev_user/sigma/eig_old/iter/piters` 扩展参数),打印特征值(ES25.17)
  和全部 10 个非对角广义质量项(与 MYSTRAN `CALC_GEN_MASS` 相同的
  `MAXMIJ` 分析)。
- `ARPACK_LANCZOS_EIG.f` — MYSTRAN 原样(7452 行,module)。
- 其余 `.f90` — 最小化的 MYSTRAN 依赖模块(`PENTIUM_II_KIND`, `IOUNT1`,
  `SCONTR`, `TIMDAT`, `MODEL_STUF`, `SuperLU_STUF`, `PARAMS`, 4 个
  `*_Interface`, `ARPACK_UTIL`, `ARPACK_INFO_MSG` 原样)。
- `stubs.f` — `DSBAND` 引用的 MYSTRAN/LAPACK 例程链接占位(driver 不用
  `DSBAND`,不会执行)。
- `lapack/` — Reference-LAPACK 的 BLAS/LAPACK 子集(纯 Fortran),**不转换**,
  同时链接进 Fortran 与 C++ 两个可执行文件,保证差异只来自
  `ARPACK_LANCZOS_EIG` 的转换本身。

## 差异(验证输出)

```
Fortran:  MAXMIJ=-4.09E-16 ROW= 4 COL= 5   |  C++:  MAXMIJ=+7.77E-16 ROW= 2 COL= 4
Fortran:  1 -6.63338662973387727E+01       |  C++:  1 -6.63338662973388171E+01
...(位置 ROW/COL 整数不同 + 特征值最后 1-2 ULP 不同)
```

## 配置支持

- **i4 (gfortran/ifort)**:合法案例 — Fortran 编译运行 exit 0,
  deepf2c 转换后 C++ 输出 DIFF(MAXMIJ 位置整数不同)。
- **i8**:案例的 Fortran 侧(ARPACK_LANCZOS_EIG.f 原样)在
  `-fdefault-integer-8` 下固有编译失败(MYSTRAN 内嵌 ARPACK 的 INTEGER
  字面量/`INTEGER(LONG)` 混用),MYSTRAN 生产本身仅支持 i4,故该案例
  不适用于 i8 配置。

## 生产溯源

- stem: `ARPACK/ARPACK_LANCZOS_EIG.f`(modules 目录)
- deck: `103_one_subcase.bdf` → FAIL 103_one_subcase.bdf (2 diffs)
- bisect 日志: `build_mystran/bisect_logs/020.log`
- isolate 复核: `isolate_stem_check.py` 单转该 stem(含消费者闭包)即 FAIL
