# fix: read_end_empty — Empty-format READ with no data items in io.h read_builder

## 问题描述

`test/read_end_empty.f` 包含如下 Fortran 代码：

```fortran
      program prog
      num = 0
10    read(5, fmt='()', end=20)
      num = num + 1
      goto 10
20    continue
      write(6, *) num
      end
```

此程序从 stdin 读取记录，每读到一个记录 `num` 加 1，直到 EOF 跳到标签 20。空输入时应在 EOF 处直接跳到 20 打印 `0`。

生成的 C++ 代码：

```cpp
auto _f2c_rd = f2c::read(5, "()");
_f2c_rd;  // ← 无数据项时这是空操作，不触发实际读取
if (_f2c_rd.was_eof() || (_f2c_rd.fp && feof(_f2c_rd.fp))) goto label_20;
```

由于 `READ` 没有数据项（空 `items_part`），`operator,()` 从未被调用，`fgets()` 未执行，`was_eof()` 始终返回 `false`，导致死循环。

## 修改方案

### 1. `deepf2c/runtime/io.h` — 新增 `read_builder::_consume_record()` 方法

新增公有方法，在没有数据项时主动读取/丢弃一条记录并正确设置 `end_of_file` / `read_error` 标志：

```cpp
void _consume_record() {
    if (!fp) {
        end_of_file = (rec_num == 0);
        read_error = (rec_num != 0);
        return;
    }
    // 类似 operator,() 中 item_index == 0 时的首次记录读取逻辑
    if (rec_num != 0) {
        // 直接访问
        _seek_to_record();
        // ... 读一条记录
    } else if (!fgets(_record_buf, sizeof(_record_buf), fp)) {
        end_of_file = feof(fp) != 0;
        if (!end_of_file) read_error = true;
    } else {
        // 成功：去掉换行，清除 EOF 标志
        size_t len = strlen(_record_buf);
        if (len > 0 && _record_buf[len-1] == '\n')
            _record_buf[len-1] = '\0';
        clearerr(fp);
    }
}
```

### 2. `deepf2c/codegen/generator.py` — 空数据项时调用 `_consume_record()`

在有 `ERR=`/`END=` 的 READ 语句中，当 `items_part` 为空时，不生成空语句 `_f2c_rd;`，改为调用 `_f2c_rd._consume_record();`：

```python
if items_part:
    self._emit(f'_f2c_rd{items_part};')
else:
    # No data items: still need to consume a record for
    # proper end=/err= detection (e.g. read(5,'()',end=20))
    self._emit('_f2c_rd._consume_record();')
```

## 变更文件

| 文件 | 变更说明 |
|------|---------|
| `deepf2c/runtime/io.h` | 在 `read_builder` 中新增 `_consume_record()` 方法 |
| `deepf2c/codegen/generator.py` | `_read_io_spec()` 中空数据项时调用 `_consume_record()` |

## 测试结果

```
$ python3 run.py --fc ifort --run diff read_end_empty --clean
...
  Phase                Total    PASS    DIFF    FAIL    SKIP     Time
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  5 Compare                1       1       0       0       0     0.0s
  ────────────────── ─────── ─────── ─────── ─────── ─────── ────────
  Overall                  1       1       0       0       0     3.8s

PASS read_end_empty
```
