# fix: intrinsics_extra — GETENV/SYSTEM intrinsic support

## 问题描述

`test/intrinsics_extra.f` 调用了非标准 Fortran 内建子程序 `getenv` 和函数 `system`。生成的 C++ 代码将 `call getenv('PATH', e)` 标记为 `// call to undefined subroutine: getenv — skipped`，导致 `e` 变量保持空值，输出 PATH 环境变量时为空。

`i = system(c)` 被生成为 `F2C_ABI_PROC(system)(&c)`，但 C++ 中未定义 `system_` 函数，链接失败。

**Fortran 源码**:
```fortran
call date(d)
call time(t)
call getenv('PATH', e)
write(6, '(a)') e
call cpu_time(tm)
c = 'echo YkD'
i = system(c)
write(6, *) i
```

**预期输出**:
```
/usr/local/sbin:/usr/local/bin:...  (PATH)
YkD
                     0
```

**实际生成的关键代码**:
```cpp
// call to undefined subroutine: getenv — skipped
...
i = F2C_ABI_PROC(system)(&c);
```

## 修改方案

### 1. 运行时库: 添加 `f2c::getenv()` 和 `f2c::fortran_system()` 包装函数

在 `fortran_string.h`（`fstring<N>` 定义文件）中添加两个模板函数:

- **`f2c::getenv(name, value)`**: 调用 `std::getenv()` 获取环境变量值，按 Fortran 语义（空格填充）写入 `fstring<N>`
- **`f2c::fortran_system(cmd)`**: 将 `fstring<N>` 命令转换为 `std::string`（空终止），调用 `std::system()` 并返回退出码

放在 `fortran_string.h` 中是因为两个函数都需要操作 `fstring<N>` 类型。

### 2. 代码生成器: 处理 GETENV 子程序调用

在 `_emit_call` 方法中，在 FLUSH/FREE 处理器之后添加 GETENV 处理器:

```python
if name_upper == "GETENV" and name_upper not in self._known_subroutines:
    args = stmt.get("args", [])
    if len(args) >= 2:
        self._emit(f"f2c::getenv({self._expr_str(args[0])}, {self._expr_str(args[1])});")
    return
```

### 3. 内建函数表: 添加 SYSTEM 映射

在 `ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 表中添加:

```python
"SYSTEM": "f2c::fortran_system",
```

这使得 `i = system(c)` 被生成为 `i = f2c::fortran_system(c)` 而不是 `F2C_ABI_PROC(system)(&c)`。

### 4. 跳过无需输出的子程序

`date(d)`, `time(t)`, `cpu_time(tm)` 的调用结果未被写入输出（对应的 WRITE 语句已注释），因此保留原生成器行为（`// call to undefined subroutine: date — skipped` 等）即可，不影响输出比较。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/fortran_string.h` | 添加 `f2c::getenv()` 和 `f2c::fortran_system()` 模板函数 |
| `deepf2c/ast_nodes.py` | 在 `FORTRAN_INTRINSIC_TO_C` 中添加 `"SYSTEM": "f2c::fortran_system"` |
| `deepf2c/codegen/generator.py` | 在 `_emit_call` 中添加 GETENV 子程序处理器 |

## 测试结果

```console
$ python3 run.py --fc ifort --int8 --real8 --clean intrinsics_extra
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] intrinsics_extra ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_intrinsics_extra_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS intrinsics_extra
```

回归测试: `add_reals`, `add_strings`, `character_assign` 均保持 PASS。
