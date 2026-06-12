# fix: character_integer — CHARACTER literal assignment to INTEGER variable

## 问题描述

`test/character_integer.f` 中：

```fortran
INTEGER NM1, NM2, ELTYPE
ELTYPE = 228
IF(ELTYPE.eq.228) THEN
  NM1='RBE1'
  NM2='RBE2'
ENDIF
PRINT*, NM1
PRINT*, NM2
```

该测试将 CHARACTER 字面量（`'RBE1'`）赋值给 `INTEGER` 变量（`NM1`、`NM2`）。Fortran 语义是将字符的 ASCII 码按左对齐+空格填充方式写入整数的内存。

生成 C++ 代码在 `_emit_assignment` 中调用 `_expr_str` 将 CHARACTER 字面量转换为 C++ 字符串字面量 `"RBE1"`，然后执行 `nm1 = "RBE1"`。对 C++ `f2c_integer`（即 `int64_t`）类型无法通过编译，报错：

```
error: invalid conversion from 'const char*' to 'f2c_integer' {aka 'long int'} [-fpermissive]
```

## 修改方案

### `codegen/generator.py` — `_emit_assignment` 方法

在 HOLLERITH → integer 处理逻辑之后，添加类似处理：当赋值语句的 **目标变量是 integer 类型** 且 **值是 CHARACTER 字面量** 时，将字符串按其 ASCII 码打包为小端序整数字面量。

处理逻辑：
1. 检查目标变量类型是否为 integer 子类型（`f2c_integer`, `f2c_i4`, `f2c_i8` 等）
2. 检查值的 `lit_type` 是否为 `"CHARACTER"`
3. 如果是，将字符串字符按小端序打包（第一个字符 = 最低位字节）
4. 按 `self.int_width`（4 或 8 字节）截断或空格填充
5. 将打包后的整数值作为字面量输出

```python
# CHARACTER literal to integer target: pack chars into little-endian integer
if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
        and tgt_key):
    tgt_ctype = self._local_var_types.get(tgt_key, "")
    if tgt_ctype and "integer" in tgt_ctype.lower():
        raw = str(value.get("value", ""))
        if raw.startswith("'") and raw.endswith("'"):
            inner = raw[1:-1]
            inner = inner.replace("''", "'")
            int_size = self.int_width
            chars = inner[:int_size].ljust(int_size, ' ')
            val = 0
            for i in range(int_size):
                val |= ord(chars[i]) << (i * 8)
            val_str = str(val)
```

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/codegen/generator.py` | `_emit_assignment` 添加 CHARACTER→integer 字面量转换 |

## 测试结果

```bash
$ python3 run.py --int8 --real8 --clean character_integer
```

```
Phase 4: Run & compare (1 tests)
    [1/1] PASS character_integer
```

C++ 输出与 ifort 完全一致：
- `2314885531106099794` → `'RBE1    '` 的 8 字节小端序整数（`0x2020202031454252`）
- `2314885531122877010` → `'RBE2    '` 的 8 字节小端序整数（`0x2020202032454252`）
