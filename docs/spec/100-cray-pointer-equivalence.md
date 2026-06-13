# fix: Cray pointer EQUIVALENCE — 支持 Cray POINTER 变量出现在 EQUIVALENCE 语句中

## 问题描述

Fortran 测试文件 `equivalence_13.f` 使用了 Cray POINTER 与 EQUIVALENCE 的组合：

```fortran
INTEGER*8 XNSTRNPTRS(2)
POINTER ( DYNWORKOFF0PTR, A(*) )
POINTER ( DYNWORKOFF4PTR, B(*) )
POINTER ( DYNWORKOFF4PTR, C(*) )
EQUIVALENCE ( XNSTRNPTRS(  1), DYNWORKOFF0PTR )
EQUIVALENCE ( XNSTRNPTRS(  2), DYNWORKOFF4PTR )
```

生成的 C++ 代码存在三个问题：

1. **类型不匹配**：EQUIVALENCE 别名引用使用隐式类型规则（`DYNWORKOFF0PTR` 以 D 开头 → `f2c_real`），实际应与被共享的基变量 `XNSTRNPTRS` 的类型一致（`INTEGER*8` → `f2c_i8`）

2. **重复声明冲突**：EQUIVALENCE 已发出 `f2c_real& dynworkoff0ptr = xnstrnptrs[...]`，后续 `_emit_pointer_stmt()` 又发出 `f2c_ptr_int dynworkoff0ptr;`，导致冲突

3. **指针目标未更新**：赋值 `xnstrnptrs[0] = malloc(40)` 后，Cray 指针目标 `A`（pointee）未更新为新地址，因为自动更新逻辑仅检查目标是否在 `_pointee_map.values()` 中，而 `xnstrnptrs` 不在其中

## 修改方案

### 1. EQUIVALENCE 别名类型修正

在 `_emit_equivalence_refs()` 中，当别名变量没有显式类型声明时，优先使用基变量的显式类型，而不是隐式类型规则：

```python
# Before:
c_type = explicit_types.get(vname, self._get_implicit_type(scope_unit, vname))
# After:
c_type = explicit_types.get(vname, explicit_types.get(base_name, self._get_implicit_type(scope_unit, vname)))
```

### 2. 防止 EQUIVALENCE 别名重复声明

在发出 EQUIVALENCE 引用后，将别名名添加至 `_emitted_vars` 和 `_local_var_types`，使后续的 `_emit_pointer_stmt()` 跳过声明：

```python
if vname not in self._emitted_vars:
    self._emitted_vars.add(vname)
if vname not in self._local_var_types:
    self._local_var_types[vname] = c_type
```

### 3. 通过 EQUIVALENCE 基变量赋值后更新指针目标

构建反向映射 `_equiv_cray_ptr_reverse: dict[str, list]`，记录 EQUIVALENCE 基变量名 → Cray POINTER 变量名列表。在 `_emit_assignment()` 中，若目标变量是某个 Cray POINTER 的 EQUIVALENCE 基，则发出 pointee 更新：

```python
# Build reverse mapping during _emit_equivalence_refs
if vname in self._pointee_map.values():
    self._equiv_cray_ptr_reverse.setdefault(base_name, []).append(vname)

# In _emit_assignment, after regular pointee auto-update:
if (tgt_key and hasattr(self, '_equiv_cray_ptr_reverse')
        and tgt_key in self._equiv_cray_ptr_reverse):
    for alias_name in self._equiv_cray_ptr_reverse[tgt_key]:
        for pointee_name, ptr_name in self._pointee_map.items():
            if ptr_name == alias_name:
                pointee_type = self._local_var_types.get(pointee_name, "f2c_integer")
                self._emit(f"{pointee_name} = reinterpret_cast<{pointee_type}*>({alias_name});")
```

### 4. `_emit_pointer_stmt` 中已预定义的指针变量初始化

添加 `ptr_previously_emitted` 标记，用于判断指针变量是否在当前 `_emit_pointer_stmt` 调用之前已被发出。仅在变量已预声明时初始化 pointee，避免为当前调用刚声明的普通 Cray 指针重复初始化：

```python
ptr_previously_emitted = ptr_name in self._emitted_vars
# ... emit declaration (skipped if already emitted) ...
elif ptr_name in self._local_var_types and (ptr_previously_emitted or ptr_name not in self._emitted_vars):
    self._emit(f"{pointee_name} = reinterpret_cast<{pointee_type}*>({ptr_name});")
```

## 变更文件

| 文件 | 变更描述 |
|------|----------|
| `deepf2c/codegen/generator.py` | 4 处修改：EQUIVALENCE 类型解析（使用基变量类型）、EQUIVALENCE 别名添加到 `_emitted_vars` 和 `_local_var_types`、构建反向 EQUIVALENCE-Cray 指针映射、`_emit_assignment` 中 pointee 更新、`_emit_pointer_stmt` 中 `ptr_previously_emitted` 标记 |

## 测试结果

```
python3 run.py --run diff equivalence_13 --fc ifort --cc g++ --int8 --real8 --clean

Phase 4: Run & compare (1 tests)
    [1/1] PASS equivalence_13
```
