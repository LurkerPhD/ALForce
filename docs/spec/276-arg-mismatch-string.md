# fix: arg_mismatch_string — CHARACTER length mismatch handling

## 问题描述

`test/arg_mismatch_string.f` 测试将不同长度的 CHARACTER 变量传递给子程序：

- CHARACTER*5 传递给 CHARACTER*10 → 缓冲区越界读
- CHARACTER*30 传递给 CHARACTER*20 → 正常（大→小安全）
- CHARACTER 传递给 CHARACTER*(*) → 使用 hidden length 参数，正常工作

生成的 C++ 代码在 `sub_char(short, 5)` 调用处直接传 `&short_`（fstring<5>）到期望 fstring<10> 的参数，导致读取 5 字节越界，输出垃圾数据。

此外，Fortran 格式 `(a,i2,a,a)` 有 4 个格式项但传递了 5 个数据项（多出的 `']'`），Fortran 会换行并用第一个 `a` 格式输出剩下的项。但 C++ runtime 的 `data_spec_start` 跳过了 `%s` 格式项，导致多余的字符用整数格式 `%2ld` 输出（打印字符 `]` 的十进制值 93）。

## 修改方案

### 1. generator.py — 调用处 fstring padding

在 `_emit_call` 的类型不匹配处理中，当参数类型为 `f2c::fstring<N>` 而被调函数期望 `f2c::fstring<M>` 且 N < M 时，生成一个零初始化临时变量 `f2c::fstring<M>`，将前 N 字节拷贝进去，然后将临时变量地址传递给被调函数：

```python
_m_a = _re_fs.match(r"f2c::fstring<(\d+)>", arg_ctype)
_m_e = _re_fs.match(r"f2c::fstring<(\d+)>", expected_ctype)
if _m_a and _m_e:
    _n_a = int(_m_a.group(1))
    _n_e = int(_m_e.group(1))
    if _n_a < _n_e:
        # 创建临时变量 padding 到期望长度
        pre_lines.append(f"{expected_ctype} {_tp} = {{}};")
        pre_lines.append(f"std::memcpy(&{_tp}, &{_sn}, {_n_a});")
        arg_strs.append(f"&{_tp}")
```

### 2. generator.py — 子程序声明类型含 CHARACTER 长度

修复了 `_subroutine_decl_types` 中 CHARACTER 类型的记录，将 `"CHARACTER"` 扩展到 `"CHARACTER*N"`，使后续类型不匹配检测能正确触发：

```python
if vt == "CHARACTER":
    _cl = stmt.get("length", 0)
    if _cl > 0:
        _vt_full = f"CHARACTER*{_cl}"
```

### 3. write.h — 格式回绕起始位置修复

将 `data_spec_start` 固定为 0，使格式回绕（format wrap-around）时从第一个格式项开始（包括 `%s`），而非跳过 `%s` 格式：

```cpp
data_spec_start = 0;
```

这保证了在 `(a,i2,a,a)` 格式中，多余的字符参数能用正确的 `%s`（`%c`）格式输出。

## 变更文件

| 文件 | 修改内容 |
|------|---------|
| `deepf2c/codegen/generator.py` | 调用处 fstring<N>→fstring<M> padding；子程序声明类型含 CHARACTER 长度 |
| `deepf2c/runtime/write.h` | `data_spec_start` 固定为 0，格式回绕包含 `%s` |

## 测试结果

```
$ python3 run.py --run diff arg_mismatch_string --int8 --real8 --clean --fc ifort
Phase 1: CMake configure ... ✓
Phase 2: Convert Fortran → C++ ... ✓
Phase 3: Build C++ executables ... ✓
Phase 4: Run & compare ... PASS
```

**PASS** — 退归测试：原有 12 个已 PASS 的字符/格式相关测试均无回归。
