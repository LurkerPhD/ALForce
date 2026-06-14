# fix: write_stmt_1 — 嵌套 I/O 抑制与记录分割

## 问题描述

`test/write_stmt_1.f` 在 I/O 列表中调用了含 I/O 操作的函数：

```fortran
program prog
x = 23
write(*,*) x, f(x)  ! Not allowed because f() does I/O.
end

function f(X)
integer f
write(*,*) x
f = x*2
RETURN
end
```

ifort 的行为：当 `write(*,*) x, f(x)` 中 `f(x)` 内部也执行 WRITE 时，内部的 WRITE 输出被抑制，且外层 WRITE 在调用 `f` 前后自动分割记录。

修改前 C++ 输出将三个值全部输出在同一行：
```
   23.0000000000000     
   23.0000000000000                         46
```

期望的 ifort 输出（仅两个记录，内部 WRITE 被抑制）：
```
   23.0000000000000     
   46.0000000000000
```

## 修改方案

### 1. 运行时（`deepf2c/runtime/write.h`）

- 添加 `f2c_write_depth`（`thread_local int`）计数器追踪写嵌套深度
- 添加 `f2c_nested_write_occurred`（`thread_local bool`）标记嵌套写事件
- `write_builder` 新增 `_nested` 标志位
- 构造函数中递增深度计数器，深度 > 1 时标记 `_nested = true`
- `operator,` 检查 `_nested` 并跳过输出；检查 `f2c_nested_write_occurred` 并自动换行分割记录
- 析构函数递减深度计数器，嵌套写时设置 `f2c_nested_write_occurred = true` 并跳过实际输出

### 2. 代码生成（`deepf2c/codegen/generator.py`）

- 移除 I/O 列表中普通函数调用的提取（hoisting）逻辑
- 仅保留 ELEMENTAL 函数+数组参数的提取（需要 `f2c::ido` 展开）
- 普通用户函数调用直接内联到 `f2c::write()` 的逗号链中，让运行时嵌套检测机制处理 I/O 抑制

### 核心原理

```cpp
// 修改后生成的代码
f2c::write(6), x, F2C_ABI_PROC(f)(&_f2c_tmp_0);
```

执行流程：
1. 外层 `write_builder` 创建，深度 = 1
2. `, x` 写入 x=23 到缓冲区
3. `, F2C_ABI_PROC(f)(&_f2c_tmp_0)` 调用 f()，内部 `write_builder` 深度 = 2 → 抑制输出 → 析构时设置 `f2c_nested_write_occurred = true`
4. `operator,` 检测到嵌套写标志，自动换行分割记录
5. 写入 f() 返回值 46 到新记录

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | 添加嵌套 I/O 深度计数器、嵌套写标志、`_nested` 标志位；修改构造、析构、`operator,` 方法 |
| `deepf2c/codegen/generator.py` | 移除普通函数调用的 I/O 列表提取逻辑，仅保留 ELEMENTAL+数组的特殊处理 |

## 测试结果

```bash
$ python3 run.py write_stmt_1 --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS write_stmt_1
```

回归测试（57 个覆盖各类 I/O 的测试用例）：全部 PASS，无回归。
