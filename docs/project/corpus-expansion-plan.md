# ALForce Corpus Expansion Plan (PDD → EDD)

This document tracks the multi-batch expansion of ALForce's real-world Fortran corpus benchmark (`benchmark/<NNN>-<name>/`, admitted via `ALCorpora/bench.py`). Every admitted corpus must have **deterministic verification** (native CTest or golden reference decks) and pass all 4 PDD gates: native build, native verification, §A protocol rebuild, and §B verification parity on both native and replay builds.

## Batch 1 — Fast, Low-Dependency CMake + CTest (Legacy + Modern Mix)

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 008 | `stdlib` | `fortran-lang/stdlib` | Modern F2008/F2018 | CMake + CTest (427 tests) | None (uses `test-drive`) | `pdd_pass` | 634 units, 455 products, 427/427 ctest; config: `configs/f2c_stdlib.json` |
| 021 | `njoy2016` | `njoy/NJOY2016` | Legacy F77→F90/F95 (96.8%) | CMake + CTest (87 tests) | None | `pdd_pass` | 39 units, 1 product, 87/87 ctest (`case_timeout_s: 300`); config: `configs/f2c_njoy2016.json` |
| 022 | `nceplibs-bufr` | `NOAA-EMC/NCEPLIBS-bufr` | Legacy F77/F90 + 25% C | CMake + CTest (106 tests) | None | `pdd_pass` | 152 units, 110 products, 106/106 ctest; config: `configs/f2c_nceplibs_bufr.json` |
| 023 | `prima` | `libprima/prima` | Modern F2008 + C bindings | CMake + CTest (20/25 tests) | None | `pdd_pass` | 79 units, 19 products, 20/20 ctest (`stress` excluded); config: `configs/f2c_prima.json` |
| 024 | `nceplibs-w3emc` | `NOAA-EMC/NCEPLIBS-w3emc` | Legacy F77/F90 (98.3%) | CMake + CTest (163 tests) | `bacio >= 2.4.0` | `pdd_pass` | 390 units, 159 products, 163/163 ctest; config: `configs/f2c_nceplibs_w3emc.json` |

## Batch 2 — Mid/Large OOP, C Interop, and Macro Templates

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 025 | `fftpack` | `fortran-lang/fftpack` | Classic F77/F90 | CMake + CTest (14 tests) | None | `pdd_pass` | 75 units, 14 products, 14/14 ctest; config: `configs/f2c_fftpack.json` |
| 026 | `bspline-fortran` | `jacobwilliams/bspline-fortran` | Modern F2008 OOP | CMake + CTest (9 tests) | None | `pdd_pass` | 21 units, 11 products, 9/9 ctest; config: `configs/f2c_bspline_fortran.json` |
| 027 | `dftd4` | `dftd4/dftd4` | Modern F2008 OOP + C API | CMake + CTest (9 tests) | BLAS/LAPACK | `pdd_pass` | 144 units, 11 products, 9/9 ctest; config: `configs/f2c_dftd4.json` |
| 028 | `tblite` | `tblite/tblite` | Modern F2008 OOP | CMake + CTest (64 tests) | BLAS/LAPACK | `pdd_pass` | 478 units, 23 products, 64/64 ctest; config: `configs/f2c_tblite.json` |
| 029 | `netcdf-fortran` | `Unidata/netcdf-fortran` | F90/F2003 `ISO_C_BINDING` | CMake + CTest (52 tests) | `libnetcdf` + `libhdf5` | `pdd_pass` | 88 units, 53 products, 52/52 ctest; config: `configs/f2c_netcdf_fortran.json` |
| 030 | `gftl` | `Goddard-Fortran-Ecosystem/gFTL` | F2008 + CPP macro templates | CMake + CTest (199 tests) | None | `pdd_pass` | 922 units, 187 products, 199/199 ctest; config: `configs/f2c_gftl.json` |
| 031 | `pfunit` | `Goddard-Fortran-Ecosystem/pFUnit` | F2008 OOP + CPP macros | CMake + CTest (35 tests) | `fArgParse`, `m4` | `pdd_pass` | 712 units, 18 products, 35/35 ctest; config: `configs/f2c_pfunit.json` |

## Batch 3 — Heavyweight Industrial Multiphysics & Legacy CAE Flagships

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 032 | `openfast` | `OpenFAST/openfast` | F95–F2008 modular CAE | CMake + CTest (158/194 tests) | BLAS/LAPACK | `pdd_pass` | 316 units, 70 products, 158/158 ctest (`Linear`/`py`/`openfast_io_library`/`IEA22MW_ModalDamping`/`5MW_OC4Jckt_DLL_WTurb_WavesIrr_MGrowth`/`StC_test_OC4Semi`/`Damped_Beam_Rotating` excluded); config: `configs/f2c_openfast.json` |
| 033 | `elmerfem` | `ElmerCSC/elmerfem` | F90/F95 + F77 solvers | CMake + CTest (1030/1031 tests) | BLAS/LAPACK | `pdd_pass` | 1029 units, 316 products, 1030/1030 ctest (`LimitDisplacementAdjoint` excluded); config: `configs/f2c_elmerfem.json` |
| 034 | `calculix` | `Dhondtguido/CalculiX` | Pure legacy F77 + C | 29 deterministic `.inp`/`.dat.ref` cases | SPOOLES/ARPACK | `pdd_pass` | 1174 units, 2 products, 29/29 ctest; config: `configs/f2c_calculix.json` |
| 035 | `dftbplus` | `dftbplus/dftbplus` | Modern F2008 | CMake + CTest (434 tests) | BLAS/LAPACK | `pdd_pass` | 344 units, 29 products, 434/434 ctest; config: `configs/f2c_dftbplus.json` |
