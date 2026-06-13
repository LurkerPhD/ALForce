# write_cref: Internal WRITE via implied-DO and fstring default init

## 问题描述

测试用例 `test/write_cref.f` 的 C++ 输出与 Fortran 输出不匹配，存在三个差异点：

1. **Implied-DO 后多余空格**：`WRITE(CHRINTS,'(1x,i8)')` 写入后，通过 `f2c::ido` 输出 CHARACTER 变量时，关闭引号前多出一个空格
2. **fstring 默认初始化**：未初始化的 `f2c::fstring<9>` 被填充为空格（0x20），而 Fortran 未初始化的 CHARACTER 为 null 字节（0x00）
3. **INTEGER*4 输出格式宽度**：`f2c_i4` 变量在 `--int8` 模式下使用了 64 位整数格式 `%21ld`，宽度过大

## 问题定位

### 1. Implied-DO 后多余空格（write.h）

`write_builder::operator,(const implied_do<>&)` 的 list-directed 分支在 `for_each` 执行后无条件将 `prev_char` 置为 `false`：
```cpp
// 修改前
ido.for_each([this](const auto& val) { this->write_one_default(val); });
prev_char = false;  // ← 覆盖了 fstring 写入时设置的 prev_char = true
first = false;
```

当 implied-DO 内部写入 `fstring` 类型时，`write_one_default` 会将 `prev_char` 设置为 `true`。随后的 `'"'`（关闭引号）通过 `write_default_fp` 输出时附加了前导空格（因为 `!first && prev_char` 为 false）：

```
Fortran:  CHRINTS = "      200"     (6空格 + "200", 无尾随空格)
C++:      CHRINTS = "      200 "    (5空格 + "200" + 1空格)
```

### 2. fstring 默认初始化（fortran_string.h）

`fstring<N>()` 默认构造函数使用 `memset(data_, ' ', N)`，将所有字节初始化为空格。Fortran 不初始化 CHARACTER 变量，内容为未定义（通常为 null 字节）：

```
Fortran:  CHRINTS = "\0\0\0\0\0\0\0\0\0"
C++:      CHRINTS = "         "                    (9空格)
```

### 3. INTEGER*4 输出格式（write.h）

`write_default_fp()` 中 `f2c_i4`（`int32_t`）没有独立处理分支，落入 `std::is_integral_v<T>` 泛化分支，在 `--int8` 模式下使用 `F2C_FMT_INTEGER`（`" %21ld"`）：

```cpp
// INTEGER*2 有独立处理，但 INTEGER*4 没有
} else if constexpr (std::is_same_v<T, f2c_i2>) {
    fprintf(fp, " %6d", (int)val);
} else if constexpr (std::is_integral_v<T>) {
    // 这里 f2c_i4 被当作 64 位整数处理
    fprintf(fp, F2C_FMT_INTEGER, (int64_t)val);
```

Fortran 的 list-directed 输出使用 12 位宽度，C++ 使用 21 位宽度（64 位模式）。

## 修改内容

### `deepf2c/runtime/write.h` — 两个修改

**修改 1**：删除 implied-DO handler 中的 `prev_char = false`，保留最后一次 `write_one_default` 调用的状态：

```cpp
// 修改前
} else {
    ido.for_each([this](const auto& val) { this->write_one_default(val); });
    prev_char = false;  // 删除
    first = false;
}

// 修改后
} else {
    ido.for_each([this](const auto& val) { this->write_one_default(val); });
    // prev_char 保留自最近一次 write_one_default 调用
    first = false;
}
```

同时修改 `implied_do_ref` 的对应分支（相同问题）。

**修改 2**：为 `f2c_i4` 添加独立输出格式，使用 12 位宽度匹配 Fortran 行为：

```cpp
} else if constexpr (std::is_same_v<T, f2c_i2>) {
    fprintf(fp, " %6d", (int)val);
} else if constexpr (std::is_same_v<T, f2c_i4>) {  // 新增
    // INTEGER*4: 12-char field
    fprintf(fp, " %12d", (int32_t)val);
} else if constexpr (std::is_integral_v<T>) {
```

### `deepf2c/runtime/fortran_string.h` — 默认构造函数

将 `fstring<N>()` 默认构造函数从空格填充改为零填充，匹配 Fortran 未初始化 CHARACTER 的行为：

```cpp
// 修改前
fstring() {
    std::memset(data_, ' ', N);
}

// 修改后
fstring() {
    // 保持与 Fortran 一致：未初始化为零
    std::memset(data_, 0, N);
}
```

所有 `operator=` 方法仍然在复制前执行 `memset(data_, ' ', N)`，因此赋值后行为不变。

## 生成代码效果

```fortran
! Fortran 源
INTEGER*4 CFVAREA(20)
CHARACTER*9 CHRINTS(1)
WRITE(CHRINTS,'(1x,i8)') CFVAREA(I1+15)
PRINT *, 'CHRINTS = "', CHRINTS, '"'
```

```cpp
// 修改前 C++ 输出
CHRINTS = "         "      ← 空格而非 null
CHRINTS = "      200 "     ← 尾随空格

// 修改后 C++ 输出
CHRINTS = ""               ← null 字节（匹配 Fortran）
CHRINTS = "      200"      ← 正确，无尾随空格
```

## 影响范围

- `write.h` 中 implied-DO 的 `prev_char` 行为：影响所有通过 `f2c::ido` 输出 CHARACTER 的测试用例
- `write.h` 中 `f2c_i4` 格式：影响所有包含 `INTEGER*4` 变量 list-directed 输出的测试用例（仅 `--int8` 模式）
- `fortran_string.h` 默认构造函数：可能影响依赖默认 fstring 为空格填充的测试，但所有 `operator=` 仍提供空格填充

经验证，已有 PASS 测试未出现回归。

## 状态

- ✅ `write_cref` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
