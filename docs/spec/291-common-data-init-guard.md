# fix: COMMON DATA one-time init guard — DATA in subprograms should not re-initialize on each call

## 问题描述

当一个 COMMON 块变量在子程序（SUBROUTINE）或函数（FUNCTION）中被 `DATA` 语句初始化时，生成的 C++ 代码会在每次调用该子程序时重新执行赋值，导致变量值被反复重置，而非仅初始化一次。

例如 `test/data_03.f`：

```fortran
subroutine sub
common /com/ num
data num /7/
write(6, *) num
num = num + 1
end

program prog
call sub
call sub
call sub
end
```

期望输出（Fortran）：
```
7
8
9
```

实际输出（修改前 C++）：
```
7
7
7
```

原因是 `DATA num /7/` 在 C++ 中直接生成了 `num = 7;` 放在了子程序体内，每次调用都会执行。

## 修改方案

在 `deepf2c/codegen/generator.py` 中，`_emit_subroutine` 和 `_emit_function` 两个方法中都有 COMMON DATA 原始赋值逻辑。修改为：

1. 在第一次检测到 COMMON DATA 时，先输出一个 `static bool` 守卫变量和 `if (!guard) {` 开始块
2. 所有 COMMON DATA 赋值放在这个守卫块内
3. 在所有赋值后设置守卫变量为 `true` 并关闭块

这样生成的 C++ 代码如下：

```cpp
static bool _f2c_comdata_init_sub = false;
if (!_f2c_comdata_init_sub) {
    // DATA initialization for COMMON variables
    num = 7;
    _f2c_comdata_init_sub = true;
}
```

守卫变量名使用 `_f2c_comdata_init_{function_name}` 格式，避免不同函数间的名字冲突。

### 不修改 `_emit_program`

主程序（PROGRAM）只执行一次，不需要守卫变量，保持原样。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_emit_function` 和 `_emit_subroutine` 中 COMMON DATA 初始化块增加 `static bool` 守卫 |

## 测试结果

```
$ python3 run.py data_03 --int8 --real8 --clean

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.4s
3 Convert                1       1       0       0       0     0.4s
4 C++ Build              1       1       0       0       0     0.9s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     3.8s
```

**PASS**
