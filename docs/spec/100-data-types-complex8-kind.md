# data_types — COMPLEX*8 kind mapping and f2c_complex component type fix

## 问题描述

测试用例 `test/data_types.f` 运行时输出与 ifort 不一致。

差异原因：

1. **COMPLEX*8 类型映射错误**：代码生成器将 `COMPLEX*8` 的 kind 值（`*8` 表示总存储字节数=8）错误地映射为 `COMPLEX*16`（16字节），导致 `COMPLEX*8` 变量生成为 `f2c_dcomplex` 而不是 `f2c_complex`。

2. **f2c_complex 组件类型错误**：当 `--real8` 启用时，`f2c_real` 变为 `double`，导致 `f2c_complex` 的组件也变为 `double`（共16字节），但 Fortran 的 `COMPLEX*8` 永远保持8字节（2 × 4-byte float）。

3. **COMPLEX*8 输出格式错误**：由于类型映射错误，`vcomplex8` 使用双精度格式输出（如 `(-30000000000.0000,-4.00000000000000)`），而 ifort 输出单精度格式（如 `(-3.0000001E+10,-4.000000)`）。

## 修改方案

### 1. parser/parser.py — 修正 COMPLEX*N 的 kind 存储

将 `COMPLEX*N` 的后缀 N（总存储字节数）除以 2，得到正确的组件 kind 值：
- `COMPLEX*8` → kind=8 → 修正为 kind=8/2=4（每个组件4字节）
- `COMPLEX*16` → kind=16 → 修正为 kind=16/2=8
- `COMPLEX*32` → kind=32 → 修正为 kind=32/2=16

```python
elif self.match(TokenKind.OPERATOR, "*"):
    self.advance()
    if self.peek().kind == TokenKind.INTEGER_LIT:
        kind = int(self.advance().value)
        # COMPLEX*N: N is total storage bytes, component kind = N/2
        if var_type == "COMPLEX":
            kind = kind // 2
```

### 2. codegen/generator.py — 更新 kind_map

将 `COMPLEX` 的 kind_map 从 `{4: "COMPLEX*8", 8: "COMPLEX*16", 32: "COMPLEX*32"}` 更新为 `{4: "COMPLEX*8", 8: "COMPLEX*16", 16: "COMPLEX*32"}`，为新的 kind=16 提供正确映射。

### 3. runtime/common.h — 固定 f2c_component 的组件类型

将 `f2c_complex` 从 `f2c_real r, i` 改为 `f2c_r4 r, i`，使其始终使用4字节浮点组件（8字节总大小），与 `--real8` 无关。

更新所有运算符重载和比较运算符，使用 `f2c_r4` 类型并添加适当的 `static_cast`。

### 4. runtime/intrinsics.h — 更新 cmplx_float

在 `cmplx_float` 添加对返回值的 `static_cast<f2c_r4>`，确保 double 参数正确转换为 float 组件。

### 5. runtime/write.h — 固定 COMPLEX*8 输出格式

将 `f2c_complex` 的写格式从动态检测（`sizeof(f2c_real)==8 ? 15 : 9`）改为固定使用单精度（9位有效数字），因为 `f2c_complex` 现在始终是单精度组件。

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | COMPLEX*N 的 kind 值除以 2 |
| `deepf2c/codegen/generator.py` | kind_map 添加 16→COMPLEX*32 |
| `deepf2c/runtime/common.h` | f2c_complex 组件改为 f2c_r4，更新运算符重载 |
| `deepf2c/runtime/intrinsics.h` | cmplx_float 添加 static_cast<f2c_r4> |
| `deepf2c/runtime/write.h` | f2c_complex 固定使用单精度写格式 |

## 测试结果

```
python3 run.py --run diff --fc ifort --int8 --real8 data_types --clean

Phase                Total    PASS    DIFF    FAIL    SKIP     Time
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
1 Configure              1       1       0       0       0     2.5s
2 Fortran Build          1       1       0       0       0     0.4s
3 Convert                1       1       0       0       0     0.4s
4 C++ Build              1       1       0       0       0     1.1s
5 Compare                1       1       0       0       0     0.0s
────────────────── ─────── ─────── ─────── ─────── ─────── ────────
Overall                  1       1       0       0       0     4.5s
```

PASS `data_types`

## 回归测试

已验证以下 COMPLEX 相关案例仍然通过：

- `complex` / `complex1` / `complex2` / `complex3`
- `compexREAL` / `compexOP`
- `complex_bug` / `complex_example`
- `data_17`
