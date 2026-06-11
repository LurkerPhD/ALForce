# Fix: Declare DO loop variables inline in for-init to avoid goto-across-initialization

## 问题

当 Fortran 代码中存在 `goto` 跨过 `do` 循环变量声明时，生成的 C++ 代码
会将 `f2c_integer i = {0}` 声明插入在 `goto` 和其目标 `label_20:` 之间，
导致 C++ 编译错误："jump to label 'label_20' crosses initialization of 'f2c_integer i'"

## 修复

1. 新增 `_do_vars` 集合追踪 do 循环变量
2. 在 `_collect_expr_names` 的 DoLoop 分支中，将循环变量加入 `_do_vars`
   而非 `names`，避免后续生成单独的声明
3. 在 `_emit_do` 中使用 `for (f2c_integer i = start; ...)` 内联声明
4. 在所有声明发射点跳过 `_do_vars` 中的变量:
   - `_pending_merge_decls`
   - `_emit_declaration` 的 `skip_names`
   - 隐式变量的 first-use 发射点
5. 每次进入新函数时清空 `_do_vars`

## 文件变更

- `deepf2c/codegen/generator.py` — 多个位置

## 影响

- New PASS: `common_name_clash_3`
