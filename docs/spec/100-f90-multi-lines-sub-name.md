# f90_multi_lines_sub_name: 支持 ENTRY 参数中含关键字（DELIM）及多行参数列表

## 问题描述

测试用例 `test/f90_multi_lines_sub_name.f90` 定义了一个子程序 `SDLLFR`，内部通过 `ENTRY` 声明了替代入口点 `SDLCFN`。该 ENTRY 的参数列表跨多行，且参数中包含 Fortran 关键字 `DELIM`。

```fortran
Subroutine SDLLFR
integer mode,sstr,send,slen,delim, &
    typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl
print*, "SDLLFR"
Entry SDLCFN (mode,sstr,send,slen,delim, &
              typein,srtflg,key,ia8,ia9,nf,psl,npsl,nprl)
print*, "SDLCFN"
end
```

预期行为：
- `call SDLCFN(...)` → 打印 `SDLCFN`
- `call SDLLFR` → 从子程序入口进入，依次打印 `SDLLFR` 和 `SDLCFN`（穿越 ENTRY 语句继续执行）

但存在两个独立问题导致 C++ 编译失败和输出不一致。

## 问题一：ENTRY 参数列表中 Fortran 关键字无法解析

### 问题定位

`DELIM` 在词法分析器中被标记为 `KEYWORD` 类型，而非 `IDENTIFIER`。`_parse_entry_params()` 方法仅接受 `IDENTIFIER` 类型的 token 作为参数名，导致 `DELIM` 被跳过。

对比：`parse_subroutine()` 方法在处理子程序参数列表时已正确处理此情况（同时接受 `IDENTIFIER` 和 `KEYWORD`）。

### 修改内容

**`deepf2c/parser/parser.py`** — `_parse_entry_params()` 方法：

```python
# 修改前
elif self.peek().kind == TokenKind.IDENTIFIER:

# 修改后
elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
```

与 `parse_subroutine()` 保持一致的参数解析逻辑。

## 问题二：ENTRY 有参数时父体语句被移除

### 问题定位

`post_process_body_entries()` 方法在处理带参数的 ENTRY 时，将 ENTRY 之后的语句（如 `print*, "SDLCFN"`）从父子程序体中移除，仅保留在 ENTRY 的 `body` 中。这导致：

- 通过子程序入口调用时，ENTRY 之后的语句不会被执行
- 输出缺失了最后一行 `SDLCFN`

### 修改内容

**`deepf2c/parser/parser.py`** — `post_process_body_entries()` 方法：

```python
# 在提取 entry_body 到 stmt.body 之后添加：
# Add extracted statements back to parent body for fall-through
new_body.extend(entry_body)
```

这样父子程序的体包含了 ENTRY 之后的语句，保证了从主子程序入口进入时能正确穿越到 ENTRY 之后的代码。

## 生成代码效果

```cpp
// sdllfr() — 主子程序入口，包含完整体
void sdllfr_() {
    f2c_integer mode = {0};
    ...
    f2c::write(6), "SDLLFR";
    f2c::write(6), "SDLCFN";  // 穿越 ENTRY 后的语句
}

// sdlcfn() — ENTRY 替代入口，从中间开始执行
void sdlcfn_(void* _p_mode, ..., void* _p_DELIM, ...) {
    f2c_integer& mode = *static_cast<f2c_integer*>(_p_mode);
    ...
    f2c::write(6), "SDLCFN";
    return;
}
```

## 影响范围

- 仅修复了 `_parse_entry_params()` 的参数解析和 ENTRY 体提取逻辑
- 不影响其他已有 PASS 测试（`alter_return_in_entry`、`alternate_return_3labels`、`alternate_return_mixed`、`add_reals`、`entry_sub_1` 等均已验证通过）
- `entry_sub_2` 的 DIFF 是预先存在的问题，与本修改无关

## 状态

- ✅ `f90_multi_lines_sub_name` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
