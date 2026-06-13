# fix: entry_sub_2 — ENTRY with SAVE 变量共享

## 问题描述

`test/entry_sub_2.f` 在 ENTRY 子程序中使用了 SAVE 变量（`last_i`、`last_j`）。主程序 `prog` 交替调用 `subi` 和 `subc`，期望 SAVE 变量在两者之间保持共享：

```fortran
subroutine subi(i)
save last_i
save last_j
last_i = i
last_j = -i
write(6, *) 'subi i:', i
entry subc(i)
last_i = last_i + 10
last_j = last_j - 10
i = last_i * last_j
end
```

原 `entry_sub_2` 输出不一致（DIFF）。生成代码中，`subi` 的 SAVE 变量声明为 `static` 局部变量，而 `subc` 入口函数将其重新声明为普通局部变量（每次调用重新初始化为 0），导致计算结果错误。

**期望输出**（ifort -i8 -r8）：
```
 subi i:                     1
 prog i:                  -121
 prog i:                  -121
 prog j:                  -441
 subi i:                     2
 prog i:                  -144
 prog i:                  -144
 prog j:                  -484
```

## 修改方案

Subroutine 类型单元已有 Function 类似的 SAVE 变量提升到文件作用域的机制（`_emit_program` 中 Function 分支的 `_fse_save_names` 逻辑），但之前仅对 body-entry（`body` 中包含 `Subroutine` 节点）启用。

本次修改扩展该机制到所有包含 `entries` 的 Subroutine 单元：

1. **`_emit_program`** — 将 SAVE 变量提升的判断条件从 `_has_body_entries` 扩展为 `_has_entries`（包含任意 entries 的情况），并将提升后的 SAVE 变量名/类型传递给 `_emit_subroutine`。
2. **`_emit_subroutine`** — 新增 `_body_entry_save_names` 和 `_body_entry_save_types` 参数。从局部 `save_names` 中移除已提升的 SAVE 变量，跳过其声明，改用 `auto&` 引用文件作用域静态变量。
3. **`_emit_subroutine_entry`** — 在 with-params 路径中，检测父过程体的 SAVE 声明，跳过这些变量的重复声明，改用 `auto&` 引用文件作用域静态变量。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | 三处修改：`_emit_program` 中 Subroutine 分支的 SAVE 提升条件扩展；`_emit_subroutine` 新增参数及 SAVE 变量引用；`_emit_subroutine_entry` 中 SAVE 变量跳过与引用 |

## 测试结果

```
$ python3 run.py --fc ifort --int8 --real8 --clean entry_sub_2
...
[1/1] PASS entry_sub_2

$ python3 run.py --fc gfortran --int8 --real8 --clean entry_sub_2
...
[1/1] PASS entry_sub_2
```

回归测试（所有 ENTRY/SAVE 相关案例）：
```
entry_sub_1 — PASS
entry_sub_3 — PASS
save_0 — PASS
save_1 — PASS
save_2 — PASS
save_3 — PASS
entry_and_format_label — PASS
entry_and_stmt — PASS
entry_data_hollerith_bug — PASS
entry_fun_2 — PASS
entry_fun_3 — PASS
entry_have_goto — PASS
```
