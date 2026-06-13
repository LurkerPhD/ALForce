# fix: 293 — COMMON DATA 初始化保护由函数级改为文件级

## 问题描述

当多个子程序（subroutine）对同一个 COMMON 块变量使用 DATA 语句初始化时，生成的 C++ 代码中每个子程序使用独立的 `static bool _f2c_comdata_init_{func_name}` 保护标志。这导致：

1. 第一次调用子程序 A 时，正确初始化 COMMON 变量
2. 第一次调用子程序 B 时，使用不同的 static 标志，重新初始化 COMMON 变量（覆盖了 A 的修改）

Fortran 标准规定：COMMON 块的 DATA 初始化在整个程序的生命周期中只执行一次（程序启动时）。多个子程序对同一 COMMON 变量的 DATA 语句，由编译器决定最终生效的值。

### 影响案例

`test/data_07.f`：
```fortran
      subroutine sub1
      common /com/ num
      data num /5/
      write(6, *) num
      num = num + 1
      end

      subroutine sub2
      common /com/ num
      data num /6/
      write(6, *) num
      num = num + 1
      end

      program prog
      call sub1
      call sub2
      end
```

ifort 输出：
```
                     6
                     7
```

修复前 C++ 输出：
```
                    6
                    6
```

**原因**：`sub1` 首次调用时初始化 `num = 6`（`_file_data_map` 中保存的是 sub2 的 DATA 值，因为后处理的覆盖前者），`sub1` 打印 6 后加一得到 7。`sub2` 首次调用时，其独立的 `_f2c_comdata_init_sub2` 为 false，重新初始化 `num = 6`，打印 6。

## 修改方案

将 COMMON DATA 初始化的 static 保护标志从 per-function（每个函数独立）改为 file-scope（文件级共享）。这样：

1. 无论哪个子程序先被调用，COMMON 块的 DATA 初始化只执行一次
2. ifort 的链接顺序语义保留：`_file_data_map` 中后处理的 DATA 值覆盖前面的

具体修改：

### `generator.py` — `generate()` 方法

在 `_emit_common_scope_vars()` 之后，增加检测是否有 COMMON 变量包含 DATA 初始化。如果有，在文件作用域（`extern "C"` 块内）插入 `static bool _f2c_comdata_init = false;`。

检测逻辑：扫描所有单元的 body，收集 COMMON 声明中的变量名，检测是否与 `file_data_map` 中的 key 重叠。

### `generator.py` — 三处 per-function guard 代码

以下三个位置的 COMMON DATA 初始化保护代码需要修改：

1. `_emit_subroutine()` — `_emit_data_init_for_sub` 分支（行 ~4115）
2. `_emit_func_body()` — 函数体生成（行 ~4702）
3. `_emit_function_body_entries()` — ENTRY 函数体（行 ~5370）

修改前：
```python
self._emit(f"static bool _f2c_comdata_init_{self.current_function} = false;")
self._emit(f"if (!_f2c_comdata_init_{self.current_function}) {{")
# ... DATA 赋值代码 ...
self._emit(f"_f2c_comdata_init_{self.current_function} = true;")
```

修改后：
```python
self._emit(f"if (!_f2c_comdata_init) {{")
# ... DATA 赋值代码 ...
self._emit(f"_f2c_comdata_init = true;")
```

移除 `static` 声明（改为文件级声明）和 `{current_function}` 后缀（统一使用共享标志）。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` — `generate()` | 增加文件级 `_f2c_comdata_init` 标志的检测与生成 |
| `deepf2c/codegen/generator.py` — `_emit_subroutine()` 中 COMMON DATA 代码块 | per-function guard → 共享文件级 guard |
| `deepf2c/codegen/generator.py` — `_emit_func_body()` 中 COMMON DATA 代码块 | 同上 |
| `deepf2c/codegen/generator.py` — `_emit_function_body_entries()` 中 COMMON DATA 代码块 | 同上 |

## 测试结果

```
$ python3 run.py --int8 --real8 --clean data_07

Phase 4: Run & compare (1 tests)
    [1/1] PASS data_07
```

回归测试（14 个已 PASS 的 COMMON+DATA 测试全部通过）：
```
[ 1/14] PASS data_03
[ 2/14] PASS data_06
[ 3/14] PASS blockdata_named
[ 4/14] PASS blockdata_unnamed
[ 5/14] PASS character_array_in_common
[ 6/14] PASS common_5
[ 7/14] PASS common_blockdata_multifile
[ 8/14] PASS common_multifile_a
[ 9/14] PASS common_multifile_b
[10/14] PASS common_symbol_names
[11/14] PASS cray_pointer_common
[12/14] PASS cray_pointer_common_equivalence
[13/14] PASS data_02
[14/14] PASS common_equivalence_5
```
