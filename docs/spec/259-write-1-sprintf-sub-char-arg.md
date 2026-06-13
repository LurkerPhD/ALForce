# fix: write_1 — sprintf_sub 中 char 参数与 %s 格式兼容

## 问题描述

`test/write_1.f` 测试中使用内部 WRITE 将格式数据写入字符串的子串：

```fortran
program prog
character buf(2,3)*4
i = 2
j = 3
buf(i,j) = '____'
write(buf(i,j)(2:3), '(i1,a1)') i, '*'
write(6, *) buf(i,j)
end
```

生成 C++ 代码中调用了 `f2c::sprintf_sub`，传入 char 类型参数 `'*'`：

```cpp
f2c::sprintf_sub(buf[...], 2, 3, "(i1,a1)", i, '*');
```

`fortran_format_to_printf` 将 Fortran 格式 `(i1,a1)` 转换为 `%d%1s`，随后 `snprintf(buf, 256, "%d%1s", i, '*')` 中 `%1s` 期望 `const char*` 但收到 `char`（提升为 `int`），导致指针解引用非法内存，产生段错误。

Fortran 输出：
```
_2*_
```

C++ 输出（段错误后无输出）：
```
(empty)
```

## 修改方案

在 `deepf2c/runtime/write.h` 中为 `sprintf_to` 和 `sprintf_sub` 两个 variadic 模板函数添加 `char`→`const char*` 转换辅助函数。当参数类型为 `char` 时，将其包装为单字符 C 字符串，使得 `%s` 系列格式能够安全处理。

原理：将 `char` 参数传入 snprintf 前通过重载的 `_sprintf_arg(char c)` 转换为指向静态缓冲区的 `const char*`，其他类型原样转发。

```cpp
template<typename T>
inline T&& _sprintf_arg(T&& arg) { return std::forward<T>(arg); }
inline const char* _sprintf_arg(char c) {
    thread_local char _f2c_buf[2] = "";
    _f2c_buf[0] = c;
    return _f2c_buf;
}
```

修改后 `sprintf_to` 和 `sprintf_sub` 中 snprintf 调用改为：

```cpp
snprintf(buf, sizeof(buf), pf.c_str(), _sprintf_arg(args)...);
```

这样 `'*'` 参数会被转换为 `"*"`，`%1s` 或 `%s` 格式可以安全使用。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 添加 `_sprintf_arg` 辅助函数；修改 `sprintf_to` 和 `sprintf_sub` 中 snprintf 传参 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean write_1
  ...
  Phase 4: Run & compare (1 tests)
      [1/1] PASS write_1
  ...
  Overall                  1       1       0       0       0     1.6s
```

回归测试：已确认 `add_reals`、`write` 等已有 PASS 案例不受影响。
