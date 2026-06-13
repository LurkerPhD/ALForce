# fix: direct_io2 — Direct-access unformatted I/O with mixed types across records

## 问题描述

`test/direct_io2.f` tests direct-access unformatted I/O with:
- Multiple `WRITE(unit, REC=n)` to scattered record positions (REC=1 through 9, out of order)
- Mixed data types: `integer`, `real`, and implicit `real` variables
- `READ(unit, REC=n)` back from those positions
- Comparison of written and read-back values

## 修改方案

No code changes were needed. The existing runtime infrastructure supporting direct-access I/O (`f2c::write().unformatted().rec()`, `f2c::read().rec().unformatted()` chains, and `f2c::open().access("DIRECT").recl()`) already handles:
- Scattered record positions written in arbitrary order
- Mixed integer/real data types
- Unformatted direct reads at arbitrary positions

The generated C++ correctly produces unformatted output identical to the ifort and gfortran baselines.

## 变更文件

None. No pipeline or runtime changes required.

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean direct_io2
  ...
  Phase 5 Compare   1       1       0       0       0     0.0s
  Overall           1       1       0       0       0     4.0s

$ python3 run.py --fc gfortran --int8 --real8 --clean direct_io2
  ...
  Phase 5 Compare   1       1       0       0       0     0.0s
  Overall           1       1       0       0       0     3.5s

  -> PASS (both compilers)
```
