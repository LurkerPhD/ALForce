# fix: A-format read fstring field padding — `read_iostat_from_file`

## 问题描述

Fortran `read_iostat_from_file.f` 测试案例中，从文件读取 `CHARACTER*2` 变量时使用 `fmt='(a3)'` 格式。文件内容为 `"12"`（2 字节）。Fortran A 格式规则：
1. 字段宽度 w=3，但记录仅有 2 字节
2. Fortran 用空格补齐到 w=3 字节：`"12 "`
3. w=3 > 变量长度 cap=2，取最右边 2 字节：`"2 "`

而 C++ 输出为 `"12"`（未做空格补齐，直接左对齐），导致 DIFF。

C++ 原始输出（错误）：
```
 F T F "12"
```

ifort 参考输出（正确）：
```
 F T F "2 "
```

## 修改方案

修改 `deepf2c/runtime/io.h` 中 `read_builder::operator,` 的 A 格式分支（`is_fstring<T>`）。

原始逻辑：`int field_len = std::min(w, avail)` 将字段截断为可用长度，然后根据 `field_len` 与 `cap` 的比较做左/右对齐。

修复逻辑：始终构建一个 w 字节的字段缓冲区，用空格填充不足部分，然后应用 A 格式规则：
- w <= cap：左对齐（拷贝 w 字节到变量开头）
- w > cap：右对齐（取最右侧 cap 字节）

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/runtime/io.h` | A 格式 fstring 读取：构建 w 字节字段，不足部分用空格填充，再应用左/右对齐规则 |

## 测试结果

```
$ python3 run.py read_iostat_from_file --int8 --real8 --clean --fc ifort
...
    [1/1] PASS read_iostat_from_file
  ──────────────────────────────────────────────────
  Phase                Total    PASS    DIFF    FAIL
  5 Compare                1       1       0       0
  ──────────────────────────────────────────────────
  Overall                  1       1       0       0
  ──────────────────────────────────────────────────

$ python3 run.py read_iostat_end_err_1 read_iostat_end_err_2 open_recl_direct --int8 --real8 --clean --fc ifort
...
  5 Compare                3       3       0       0
  ──────────────────────────────────────────────────
  Overall                  3       3       0       0
  ──────────────────────────────────────────────────
```
