# fix: intrinsics_iargc_getarg — IARGC/GETARG intrinsic support

## 问题描述

`test/intrinsics_iargc_getarg.f` 调用了 Fortran 内建函数 `iargc()` 和子程序 `getarg()`，分别用于获取命令行参数数量和获取指定索引的命令行参数。

生成的 C++ 代码将 `iargc()` 生成为 `F2C_ABI_PROC(iargc)()`（期望链接一个外部符号），将 `call getarg(i, buf(i))` 标记为 `// call to undefined subroutine: getarg — skipped`。

**Fortran 源码**:
```fortran
n = iargc()
call getarg(i, buf(i))
```

**实际生成的关键代码**:
```cpp
n = F2C_ABI_PROC(iargc)();
// call to undefined subroutine: getarg — skipped
```

**预期输出**: 运行时不带参数时输出:
```
A
B
C
```

## 修改方案

### 1. 运行时库: 添加 `f2c::iargc()` 和 `f2c::getarg()` 函数

在 `intrinsics.h` 中添加全局命令行参数存储和 `iargc()` 函数:

- **全局变量**: `_f2c_argc` 和 `_f2c_argv` 用于存储命令行参数
- **`f2c::init_command_args(argc, argv)`**: 从 `main()` 初始化全局存储
- **`f2c::iargc()`**: 返回 `argc - 1`（不包含程序名）

在 `fortran_string.h` 中添加 `f2c::getarg()` 函数，因为它需要操作 `fstring_view` 类型:

- **`f2c::getarg(idx, buf)`**: 将第 `idx` 个命令行参数（0-based，0=程序名）复制到缓冲区，空格填充

### 2. 内建函数表: 添加 IARGC 映射

在 `ast_nodes.py` 的 `FORTRAN_INTRINSIC_TO_C` 表中添加:

```python
"IARGC": "f2c::iargc",
```

### 3. 代码生成器: 处理 GETARG 子程序调用

在 `_emit_call` 方法中，在 GETENV 处理器之后添加 GETARG 处理器:

```python
if name_upper == "GETARG" and name_upper not in self._known_subroutines:
    args = stmt.get("args", [])
    if len(args) >= 2:
        self._emit(f"f2c::getarg({self._expr_str(args[0])}, {self._expr_str(args[1])});")
    return
```

### 4. 代码生成器: 在 main() 中初始化命令行参数

在 `_emit_program` 方法中，在 `int main(int argc, char** argv) {` 后添加:

```python
self._emit("f2c::init_command_args(argc, argv);")
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/intrinsics.h` | 添加全局 `_f2c_argc`/`_f2c_argv` 存储、`init_command_args()` 和 `iargc()` |
| `deepf2c/runtime/fortran_string.h` | 添加 `f2c::getarg()` 函数（使用 `fstring_view`） |
| `deepf2c/ast_nodes.py` | 在 `FORTRAN_INTRINSIC_TO_C` 中添加 `"IARGC": "f2c::iargc"` |
| `deepf2c/codegen/generator.py` | 在 `_emit_call` 中添加 GETARG 处理器；在 `_emit_program` 中添加 `init_command_args` 调用 |

## 测试结果

```console
$ python3 run.py --fc ifort --int8 --real8 --clean intrinsics_iargc_getarg
Phase 1: Convert Fortran → C++ (1 tests)
    [1/1] intrinsics_iargc_getarg ... ✓
Phase 2: Configure ... ✓
Phase 3: Build C++ executables (1 tests)
    [1/1] f2c_intrinsics_iargc_getarg_cpp ... ✓
Phase 4: Run & compare (1 tests)
    [1/1] PASS intrinsics_iargc_getarg
```
