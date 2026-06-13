# fix: data_27 — CHARACTER array substring DATA initialization

## 问题描述

`test/data_27.f` 使用 DATA 语句初始化 CHARACTER 数组的子串元素：

```fortran
      program prog
      character s2s*2(2)
      data s2s(1)(1:1) /'A'/
      data s2s(2)(2:2) /'b'/
      data s2s(1)(2:2) /'C'/
      data s2s(2)(1:1) /'d'/
      write(6, '(5a)') '[', s2s(1), '][', s2s(2), ']'
      end
```

期望输出（ifort -i8 -r8）：

```
[AC][db]
```

原始转换结果：
- **C++ 编译失败**: `s2s_` 未声明（`F2C_ABI_PROC(s2s)` 错误地将 s2s 当作函数调用处理）
- **DATA 初始化缺失**: 所有 4 条 DATA 语句的初始化值完全丢失
- **变量声明错误**: `f2c::fstring<2> s2s` 声明为单值而非 `s2s[2]` 数组

## 修改方案

涉及 3 处 Bug 修复，全部在 parser 和 codegen 中：

### Bug 1：声明解析 — `name*len(dim)` 维度丢失

**位置**: `parser.py::_parse_variable_list`（第 1777 行附近）

对于 `character s2s*2(2)`，原有解析顺序：
1. 读取标识符 `s2s`
2. 检查 `(` → 下一个 token 是 `*`，非 `(`，跳过维度解析
3. 消费 `*2` 作为 `var_len`
4. 创建 `VariableInfo(name="s2s", dimension=[], char_len=2)` — 维度为空！
5. 剩余的 `(2)` tokens 未被消费，被后续 skip_to_eol() 吞掉

**修复**: 在消费 `*len` 之后，添加额外的 `(dimension)` 检查，复用上方已有的维度解析逻辑。

### Bug 2：DATA 语句 — `arr(idx)(lo:hi)` 子串引用丢失

**位置**: `parser.py::parse_data`（第 2278 行附近）

对于 `data s2s(1)(1:1) /'A'/`，原有流程：
1. `s2s(1)` 正确解析为 `ArrayRef(name="s2s", indices=[Literal(1)])`
2. 检查逗号 → 下一个 token 是 `(`（非 `,`），break
3. 检查 `/` → 下一个 token 是 `(`，不匹配，值解析未进入
4. `(1:1)` 和 `'/A'/'` 完全丢失

**修复**: 在创建 ArrayRef 后，检查后续是否有 `(lo:hi)` 子串语法。若发现，用 `SubstringRef` 包装 ArrayRef 替换到 targets 中。

### Bug 3：Codegen — SubstringRef targets 未处理

**位置**: `generator.py` 多处

在 `_emit_data` 中新增 `SubstringRef` 处理分支：
- 对于 `s2s(1)(1:1)`，生成 `s2s[0].write_substr(1, 1, 'A')`
- 使用运行时 `f2c::fstring<N>::write_substr()` 方法实现子串赋值

同时在所有 `has_complex` 检查中添加 `"SubstringRef"`：
- `_build_data_map`（line ~2470）
- `_emit_program` 中 data_map 构建（line ~3668）
- `_emit_program` 中 complex DATA 分发（line ~4085）
- `_emit_subroutine` 和 `_emit_function` 中对应的分发点（line ~4531, ~5187, ~5948）

### 运行时

无需修改 runtime headers。`f2c::fstring<N>::write_substr()` 方法已存在，支持 char、string 和 c-string 参数。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | `_parse_variable_list`: `name*len(dim)` 维度解析；`parse_data`: DATA 中子串引用 `arr(idx)(lo:hi)` 解析 |
| `deepf2c/codegen/generator.py` | `_emit_data`: SubstringRef 处理；6 处 `has_complex` 检查添加 `"SubstringRef"` |

## 测试结果

```
$ python3 run.py data_27 --fc ifort --int8 --real8 --clean
...
[1/1] PASS data_27
...
Overall: 1 PASS
```
