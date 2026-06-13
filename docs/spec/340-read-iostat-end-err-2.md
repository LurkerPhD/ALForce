# fix: read_iostat_end_err_2 — READ IOSTAT/END/ERR with formatted reads from string buffer

## 问题描述

`test/read_iostat_end_err_2.f` 测试从字符串缓冲区（内部文件）进行格式化读取，同时带有 `IOSTAT=`、`END=` 和 `ERR=` 控制：

```fortran
      program prog
      character*(3) buf33
      character*(2) buf4(2)
      integer*4 k, l, m(2)
      integer ios, i
      character*(2) buf

      write(buf, '(a2)') "12"

      read(buf, fmt='(a3)', iostat=ios, end=10, err=20) buf33
      write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0, '"', buf33, '"'

      read(buf, fmt='(a3)', iostat=ios, end=101, err=20)
     @ (buf4(i), i=1,2)
      write(*,*) 'ERROR: 1'
      stop
  101 write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0

      read(buf, fmt='(i3)', iostat=ios, end=102, err=20) k, l
      write(*,*) 'ERROR: 2'
      stop
  102 write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0

      read(buf, fmt='(i3)', end=103, err=20, iostat=ios)
     @ (m(i), i=1,2)
      write(*,*) 'ERROR: 3'
      stop
  103 write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0

      write(buf, '(a2)') "0x"

      read(buf, fmt='(i2)', iostat=ios, end=10, err=204) k
      write(*,*) 'ERROR: 4'
      stop
  204 write(*,*) ios .lt. 0, ios .eq. 0, ios .gt. 0

      write(*,*) 'OK'
      goto 30

  10   write(*,*) 'ERROR: in end='
      goto 30

  20   write(*,*) 'ERROR: in err='
      goto 30

  30   continue
      end
```

该测试覆盖五种场景：

| # | 操作 | 预期 |
|---|------|------|
| 1 | 从 "12" 以 `(a3)` 读 3 字符到 `buf33`（pad with spaces） | 成功，ios=0，输出 `F T F "12 "` |
| 2 | 从 "12" 以 `(a3)` 读 2 项到 `buf4` — 格式重算触发 EOF | `END=101`，ios<0，输出 `T F F` |
| 3 | 从 "12" 以 `(i3)` 读 `k, l` — EOF | `END=102`，ios<0，输出 `T F F` |
| 4 | 从 "12" 以 `(i3)` 读 `m[2]` — EOF | `END=103`，ios<0，输出 `T F F` |
| 5 | 从 "0x" 以 `(i2)` 读 `k` — 格式错误 | `ERR=204`，ios>0，输出 `F F T` |

## 已有修复

本案例由以下已有修复联合解决，无需新增代码变更：

1. **格式重算（spec 334）**：`read_builder::operator,()` 中格式说明用尽且仍有数据项时，读取下一条记录并重置 `item_index = 0`。若 EOF 则设置 `end_of_file` 标志，触发 `END=` 跳转。

2. **`read_error` 标志（spec 17/336）**：`read_builder` 新增 `bool read_error` 成员，在 `fscanf` 返回 0（格式不匹配）或遇到整数解析错误时设置。通过 `ok()` 访问器配合块模式生成 `if (!_f2c_rd.ok()) goto label_xx;`，处理 `ERR=` 跳转。

3. **IOSTAT 设置（已有代码）**：`iostat(ios)` 在成功时设置 `ios=0`，EOF 时设置 `ios<0`，错误时设置 `ios>0`。

4. **字符串读取 `read_str`（已有代码）**：从 `f2c::fstring` 缓冲区读取，正确处理固定长度字符串的格式化读取。

5. **续行处理（已有代码）**：Fortran 续行符 `@` 已被 lexer/parser 正确处理，连接为单行 READ。

## 变更文件

无代码变更。本案例由已有修复（spec 17 + spec 334 + spec 336）覆盖。

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean --compare-mode live read_iostat_end_err_2
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     4.2s
```
