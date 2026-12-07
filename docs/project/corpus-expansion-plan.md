# ALForce Corpus Expansion Plan (PDD → EDD)

This document tracks the multi-batch expansion of ALForce's real-world Fortran corpus benchmark (`benchmark/<NNN>-<name>/`, admitted via `ALCorpora/bench.py`). Every admitted corpus must have **deterministic verification** (native CTest or golden reference decks) and pass all 4 PDD gates: native build, native verification, §A protocol rebuild, and §B verification parity on both native and replay builds.

## Batch 1 — Fast, Low-Dependency CMake + CTest (Legacy + Modern Mix)

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 008 | `stdlib` | `fortran-lang/stdlib` | Modern F2008/F2018 | CMake + CTest (427 tests) | None (uses `test-drive`) | `pdd_pass` | 634 units (626 Fortran), 455 products, 427/427 ctest; config: `configs/f2c_stdlib.json` |
| 021 | `njoy2016` | `njoy/NJOY2016` | Legacy F77→F90/F95 (96.8%) | CMake + CTest (87 tests) | None | `blocked_pdd` | Native 87/87 PASS, §A 1 product OK; §B-project fails 3/87 (`Test17`, `Test76`, `Test80`) at `ALCorpora`'s hardcoded `ctest --timeout 60` |
| 022 | `nceplibs-bufr` | `NOAA-EMC/NCEPLIBS-bufr` | Legacy F77/F90 + 25% C | CMake + CTest | None | `blocked_pdd` | Ninja rejects duplicate `.mod` target (`test/share_errstr_intest7.mod` built by both `intest7_4` and `intest7_8`) |
| 023 | `prima` | `libprima/prima` | Modern F2008 + C bindings | CMake + CTest | None | `blocked_pdd` | Native build OK with `-DPRIMA_ENABLE_EXAMPLES=ON -DPRIMA_ENABLE_TESTING=ON`; `stress_c_exe cobyla` runs >11 min (exceeds `ALCorpora`'s 60s `case_timeout_s`) |
| 024 | `nceplibs-w3emc` | `NOAA-EMC/NCEPLIBS-w3emc` | Legacy F77/F90 (98.3%) | CMake + CTest (86 tests) | `bacio >= 2.4.0` | `blocked_dep` | Missing external `bacio` package on host |

## Batch 2 — Mid/Large OOP, C Interop, and Macro Templates

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 025 | `fftpack` | `fortran-lang/fftpack` | Classic F77/F90 | CMake + CTest (14 tests) | None | `pdd_pass` | Unaided PASS: 75 Fortran units, 14 products, 14/14 ctest; config: `configs/f2c_fftpack.json` |
| 026 | `bspline-fortran` | `jacobwilliams/bspline-fortran` | Modern F2008 OOP | CMake + CTest (9 tests) | None | `pdd_pass` | Unaided PASS: 21 Fortran units, 11 products, 9/9 ctest; config: `configs/f2c_bspline_fortran.json` |
| 027 | `dftd4` | `dftd4/dftd4` | Modern F2008 OOP + C API | CMake + CTest (`test-drive`) | BLAS/LAPACK | `planned` | Grimme-lab dispersion library |
| 028 | `tblite` | `tblite/tblite` | Modern F2008 OOP | CMake + CTest (`test-drive`) | BLAS/LAPACK | `planned` | Tight-binding quantum chemistry |
| 029 | `netcdf-fortran` | `Unidata/netcdf-fortran` | F90/F2003 `ISO_C_BINDING` | CMake + CTest | `libnetcdf-dev` | `planned` | Heavy Fortran↔C ABI + binary I/O |
| 030 | `gftl` | `Goddard-Fortran-Ecosystem/gFTL` | F2008 + CPP macro templates | CMake + CTest | None | `planned` | Preprocessor macro generic containers |
| 031 | `pfunit` | `Goddard-Fortran-Ecosystem/pFUnit` | F2008 OOP + CPP macros | CMake + CTest | `fArgParse` | `planned` | Fortran OOP unit-testing framework |

## Batch 3 — Heavyweight Industrial Multiphysics & Legacy CAE Flagships

| # | Corpus | Repo | Fortran Era | Verification | Deps | Status | Notes |
|---|---|---|---|---|---|---|---|
| 032 | `openfast` | `OpenFAST/openfast` | F95–F2008 modular CAE | CMake + CTest (`reg_tests/`) | BLAS/LAPACK | `planned` | NREL wind-turbine multiphysics CAE |
| 033 | `elmerfem` | `ElmerCSC/elmerfem` | F90/F95 + F77 solvers | CMake + CTest (1000+ cases) | BLAS/LAPACK | `planned` | Industrial multiphysics FEM (non-MPI mode) |
| 034 | `calculix` | `Dhondtguido/CalculiX` | Pure legacy F77 + C | 1000+ `.inp`/`.dat.ref` decks | SPOOLES/ARPACK | `planned` | Nonlinear FEM; C driver + F77 solvers |
| 035 | `dftbplus` | `dftbplus/dftbplus` | Modern F2008 | CMake + CTest | BLAS/LAPACK | `planned` | Atomistic/electronic-structure simulation |
