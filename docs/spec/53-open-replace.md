# fix: open_replace — OPEN with status='replace'/'old' already supported

## 问题描述

`test/open_replace.f` 测试用例验证 Fortran 文件 I/O 操作：
1. `OPEN(..., status='replace', ...)` 创建/覆盖文件并写入数据
2. `CLOSE(...)` 关闭文件
3. `OPEN(..., status='replace', ...)` 再次以 replace 模式打开（覆盖写入）
4. `OPEN(..., status='old', ...)` 以 old 模式打开并读取数据
5. `WRITE(*,*)` 输出读取的结果

该用例的 C++ 转换结果与 ifort 输出一致。

## 测试结果

```
python3 run.py --fc ifort --int8 --real8 --clean --run diff open_replace
```

结果：PASS

## 变更文件

无。该功能已被现有的 runtime 和 pipeline 层支持。

## 关键逻辑

- `OPEN(UNIT, status='replace', FILE='...')` → `f2c::open(unit).file("...").status("replace")`
- `OPEN(UNIT, status='old', FILE='...')` → `f2c::open(unit).file("...").status("old")`
- `CLOSE(UNIT)` → `f2c::close(unit)`
- `READ(UNIT, *)` → `f2c::read(unit),`
- `WRITE(*, *)` → `f2c::write(6),`
