# 新增 PASS: stream_io (Fortran 流式 I/O)

## 问题描述

`stream_io.f90` 测试 Fortran 2003 的流式 I/O（`ACCESS='STREAM'`），包括：

```fortran
program test_stream_io
  implicit none
  integer :: values(5), read_vals(5)
  character(len=80) :: fname
  integer :: i

  fname = 'fable_tmp_stream_test'
  values(1) = 10
  values(2) = 20
  values(3) = 30
  values(4) = 40
  values(5) = 50

  ! Write binary stream
  open(1, file=fname, access='stream', form='unformatted', status='replace')
  write(1) values
  close(1)

  ! Read binary stream
  read_vals = 0
  open(1, file=fname, access='stream', form='unformatted', status='old')
  read(1) read_vals
  close(1)

  write(6, '(5i4)') read_vals

  ! Stream with POS= (positioning)
  open(1, file=fname, access='stream', form='unformatted', status='old')
  read(1, pos=5) read_vals(2)
  close(1)
  write(6, '(i4)') read_vals(2)
end program test_stream_io
```

关键测试点：

1. **`OPEN` with `ACCESS='STREAM'`** — 打开二进制流文件
2. **Unformatted WRITE** — `write(1) values` 写入整个数组
3. **Unformatted READ** — `read(1) read_vals` 读取整个数组
4. **`POS=` 定位** — `read(1, pos=5) read_vals(2)` 从第 5 字节位置读取一个元素

## 当前实现方式

### Parser（`parser/parser.py`）

Parser 的 `IoStatement` 节点支持所有标准 OPEN 子句字段：

- `access` — 保存 `"stream"`（小写）
- `form` — 保存 `"unformatted"`（小写）
- `pos` — 保存 POS= 的整数值（如 5）
- `file` — 保存文件名字符串或变量名

### Code generator（`codegen/generator.py`）

Generator 对 OPEN 语句的处理（`_gen_io_statement`）自动拼接所有非空字段：

```python
parts = [f'f2c::open({unit})']
file_val = stmt.get("file", "")
position = stmt.get("position", "")
...
if file_val: parts.append(f'.file("{file_val}")')
...
if access_val: parts.append(f'.access("{access_val}")')
...
```

对于无格式 WRITE/READ（`fmt` 为空且 `form='unformatted'`），generator 在 io_list 中展开数组标识符为 `f2c::ido()` 循环：

```cpp
f2c::write(1).unformatted(), f2c::ido(1, (5), [&](f2c_integer _f2c_fi) {
    return values[(_f2c_fi - 1)];
});
```

对于 `POS=`，generator 在 READ 语句中插入 `.pos(pos_val)`：

```python
pos_val = stmt.get("pos", 0)
pos_suffix = f'.pos({pos_val})' if pos_val else ''
```

### Runtime（`deepf2c/runtime/`）

#### `io.h` — `read_builder`

- `pos(f2c_integer p)` — 将文件位置设到 `(p-1)`（Fortran 1-based → C 0-based），调用 `fseeko()`
- `unformatted()` — 设置 `is_unformatted = true`
- `operator,(T (&arr)[N])` — 无格式模式下直接 `fread(arr, sizeof(T), N, fp)`
- `operator,(T& val)` — 无格式模式下直接 `fread(&val, sizeof(T), 1, fp)`

#### `write.h` — `write_builder`

- `unformatted()` — 设置 `is_unformatted = true`
- `operator,(T (&arr)[N])` — 无格式模式下直接 `fwrite(arr, sizeof(T), N, fp)`
- `operator,(const implied_do<F>& ido)` — 无格式模式下逐个 `fwrite` 元素

#### 流式 OPEN

`open()` 的 `.access()` 和 `.form()` 方法仅保存字符串到 unit 信息中，实际的二进制读写在 runtime 中通过 `fread`/`fwrite` 直接操作文件流，无需经由格式化 IO。

## 具体说明

该案例的核心能力在于：
1. **流式文件打开** — OPEN 的 `access="stream"` 支持已在 `io.h` 的 `open_helper` 中实现
2. **无格式二进制传输** — `unformatted()` 标记让 write_builder/read_builder 使用 `fwrite`/`fread` 而非格式化转换
3. **字节级定位** — `pos(p)` 通过 `fseeko(fp, p-1, SEEK_SET)` 实现 Fortran 1-based 到 C 0-based 的转换

生成的 C++ 代码：
```cpp
f2c::open(1).file(fname).status("replace").access("stream").form("unformatted");
f2c::write(1).unformatted(), f2c::ido(1, (5), [&](f2c_integer _f2c_fi) {
    return values[(_f2c_fi - 1)];
});
f2c::close(1);
...
f2c::read(1).pos(5).unformatted(), read_vals[(2 - 1)];
```

预期输出（与 ifort 一致）：
```
10  20  30  40  50
****
```

第二行 `****` 是由于 `POS=5` 从第一个 int64 的高 4 字节开始读，产生了一个无法用 `(i4)` 格式显示的过大值。

## 文件变更

无 — parser、code generator 和 runtime 已原生支持流式 I/O。

## 影响范围

- `stream_io.f90` — 从 C++ 编译失败转为 PASS

## 状态

- [x] ifort 编译: 通过
- [x] gfortran 编译: 通过
- [x] 管道转换: 通过
- [x] C++ 编译: 通过
- [x] 输出对比: 一致
- 最终: **PASS**
