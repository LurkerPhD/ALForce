# fix: open_pad_iostat — PAD specifier control and OPEN IOSTAT for missing file

## 问题描述

`test/open_pad_iostat.f` 测试 Fortran OPEN 的 `PAD=` 说明符和 `IOSTAT=` 返回码：

```fortran
c     Read with PAD='NO': short records not padded
      open(1, file='fable_tmp_pad_test',
     &  form='formatted',
     &  status='old',
     &  pad='no')
      read(1, '(a10)', end=10, err=10) str
```

有两个问题导致 C++ 输出与 ifort 不一致：

**问题 1：PAD='NO' 未实现**  
当 `PAD='NO'` 且格式化读取的字段宽度超过记录长度时，Fortran 应报错（触发 `err=` 分支）。C++ 运行时总是填充空格（PAD='YES' 行为），因此短记录读取成功而不报错。

**问题 2：OPEN IOSTAT 不匹配**  
打开不存在的文件时（STATUS='OLD'），ifort 返回 IOSTAT=29，但 C++ 运行时返回 2。

```
Fortran:                        C++:
PAD=YES: [hello     ]           PAD=YES: [hello     ]
PAD=NO: read failed (expected)  PAD=NO: [hello     ]      ← 应报错
OPEN iostat for missing file: 29  OPEN iostat ...:     2  ← 应返回 29
```

## 修改方案

### 1. 修正 OPEN IOSTAT 错误码

在 `deepf2c/runtime/io.h` 中，将 STATUS='OLD' 文件未找到的 IOSTAT 值从 2 改为 29，以匹配 ifort 行为。

### 2. 实现 PAD='NO' 短记录错误

在 `deepf2c/runtime/io.h` 的格式化读取操作符中，添加 PAD 检查：

- **fstring 路径**（`(A10)` 格式读入 `character*N` 变量）：当 `avail < w`（可用字符少于字段宽度）且单元的 PAD='NO' 时，设置 `read_error = true` 并提前返回，触发 `err=` 分支
- **非 fstring 路径**（A 格式读入非字符串变量、I/F/E/D 格式）：同样的 PAD='NO' 检查逻辑

两个路径使用相同的逻辑：通过 `unit_num` 查询 `UnitInfo.pad`，比较大小写不敏感的 "NO" 值。

## 变更文件

| 文件 | 变更内容 |
|------|----------|
| `deepf2c/runtime/io.h:187` | OPEN IOSTAT: STATUS='OLD' 失败返回值 2→29 |
| `deepf2c/runtime/io.h:558-571` | 格式化读取 fstring 路径：添加 PAD='NO' 短记录检查 |
| `deepf2c/runtime/io.h:585-600` | 格式化读取非 fstring 路径：添加 PAD='NO' 短记录检查 |

## 测试结果

```
$ python3 run.py --run diff --real8 --int8 --compare-mode live --clean open_pad_iostat
...
Phase 5: Run & compare (1 tests)
    [1/1] PASS open_pad_iostat
```

回归验证：`add_reals` 和 `write_iostat` 仍保持 PASS。
