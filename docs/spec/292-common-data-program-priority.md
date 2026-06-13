# fix: COMMON DATA program priority — PROGRAM DATA overrides SUBROUTINE DATA for COMMON variables

## 问题描述

当一个 COMMON 块变量既在 PROGRAM 中又在 SUBROUTINE 中被 `DATA` 语句初始化时，生成的 C++ 代码会先后执行两次初始化：PROGRAM 的赋值和 SUBROUTINE 的静态守卫赋值。由于 Fortran 语义中 COMMON 块 DATA 初始化优先级为 PROGRAM 优先，SUBROUTINE 的 DATA 应被忽略。

例如 `test/data_06.f`：

```fortran
subroutine sub
common /com/ num
data num /5/
write(6, *) num
num = num + 1
end

program prog
common /com/ num
data num /6/
write(6, *) num
call sub
write(6, *) num
end
```

期望输出（Fortran）：
```
6
6
7
```

实际输出（修改前 C++）：
```
6
5        ← 错误：sub 的 DATA 覆盖了 prog 的值
6        ← 错误：num=5+1=6 而非 7
```

原因是 sub 的静态守卫块中使用了 sub 自己的 DATA 值（num=5），但 Fortran 语义要求 PROGRAM 的 DATA 值（num=6）优先。

## 修改方案

在 `deepf2c/codegen/generator.py` 中，`_build_data_map()` 已正确地对 PROGRAM 和 SUBROUTINE 的 DATA 做了优先级合并：PROGRAM 覆盖 SUBROUTINE。但各函数体在生成 COMMON DATA 时使用的是自己 body 中的 DataStmt 节点，而非合并后的 `file_data_map`。

修改为：所有函数（PROGRAM / SUBROUTINE / FUNCTION / 内含 lambda）的 COMMON DATA 初始化均从 `self._file_data_map` 取值，而非各自的 DataStmt。

关键改动：

1. **`_emit_program`** 中 COMMON DATA 初始化改为遍历 `self._file_data_map` 匹配 common_names
2. **`_emit_subroutine`** 中 COMMON DATA 初始化改为遍历 `self._file_data_map` 匹配 common_names
3. **`_emit_contained_subprogram_as_lambda`** 中 COMMON DATA 初始化改为遍历 `self._file_data_map` 匹配 common_names  
4. **`_emit_function`** 中 COMMON DATA 初始化改为遍历 `self._file_data_map` 匹配 common_names

每处保留原有的静态守卫机制（`static bool _f2c_comdata_init_{funcname}`），确保初始化只执行一次。

生成的 C++ 代码：

```cpp
// PROGRAM prog
int main(...) {
    f2c_integer& num = *reinterpret_cast<f2c_integer*>(com_ + 0);
    // DATA initialization for COMMON variables
    num = 6;  // from file_data_map: program's DATA wins
    write(6), num;
    sub();
    write(6), num;
}

// SUBROUTINE sub
void sub() {
    f2c_integer& num = *reinterpret_cast<f2c_integer*>(com_ + 0);
    static bool _f2c_comdata_init_sub = false;
    if (!_f2c_comdata_init_sub) {
        // DATA initialization for COMMON variables
        num = 6;  // from file_data_map: program's 6, not subroutine's 5
        _f2c_comdata_init_sub = true;
    }
    write(6), num;
    num++;
}
```

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/codegen/generator.py` | `_emit_program` / `_emit_subroutine` / `_emit_contained_subprogram_as_lambda` / `_emit_function` 中 COMMON DATA 初始化均使用 `self._file_data_map` 而非各自的 DataStmt |

## 测试结果

```
$ python3 run.py --run diff data_06 data_03 common_5 --int8 --real8 --clean

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
3 Convert                3       3       0       0       0     1.0s
4 C++ Build              3       3       0       0       0     2.8s
5 Compare                3       3       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  3       3       0       0       0     6.3s
```

**PASS**

回归测试（57 个 COMMON + DATA 相关测试）：51 PASS，5 DIFF（全为已有 DIFF，无回归），1 FAIL（已有构建失败）。
