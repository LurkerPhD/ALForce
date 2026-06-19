# 42: COMMON symbol linkage — weak/strong symbol rules

## 问题背景

COMMON 块在 Fortran 编译器和链接器中的行为涉及强弱符号规则。当混合编译（部分 Fortran 转为 C++，其余保留 Fortran）时，需要理解链接器如何解析 COMMON 块符号的多个定义，以保证在不同场景下的正确行为。

## 符号强度规则

| 场景 | Fortran `.o` | `common_blocks.cpp` | `libf2c_common.so` | 链接结果 |
|------|-------------|---------------------|--------------------|---------|
| 纯 Fortran | 弱符号（common） | — | — | 所有引用合并到同一地址 |
| 部分转换（Fortran 尚存） | 弱符号（common） | 强符号 `char scr_[16]` | — | 强符号覆盖弱符号，统一使用 C++ 侧定义 |
| 部分转换 + `.so` | 弱符号（common） | — | 强符号（-fvisibility） | 弱符号被 `.so` 的强符号覆盖 |
| 全部转换（无 Fortran） | — | 强符号（或 `.so`） | 强符号（优先使用 `.so`） | 唯一强符号定义 |

### 要点

1. **Fortran 编译器的 COMMON 行为**：gfortran 和 ifort 对 COMMON 块生成**弱符号**（Tentative Definition / Common Symbol）。多个编译单元中同名的 COMMON 块由链接器合并到同一地址，不报重复定义错误。

2. **C++ 侧强符号**：`common_blocks.cpp` 中使用 `char scr_[16] = {0};` 生成**强符号**定义。链接时强符号优先于弱符号（Fortran `.o` 的 common symbol），因此所有引用（包括 Fortran 侧）都使用 C++ 侧分配的内存。

3. **`.so` 导出符号**：`libf2c_common.so` 使用 `__attribute__((visibility("default")))` 导出强符号。链接时主可执行文件中如果存在同名强符号，动态库中的符号被覆盖（Linux ld.so 默认行为）；如果主可执行文件中没有定义（全部转换为 C++），则动态库中的符号成为唯一定义。

4. **`-fno-common` 注意事项**：如果 C++ 端使用 `-fno-common`（gcc 10+ 默认），显式初始化 (`= {0}`) 使其成为强符号，行为不变。但如果使用未初始化的全局变量 `char scr_[16]`（无 `= {0}`），则变为 Tentative Definition，多个 C++ 编译单元之间会出现冲突。

## 推荐策略

| 阶段 | COMMON 块定义方式 | 说明 |
|------|------------------|------|
| 部分文件转 C++（有 Native Fortran） | `common_blocks.cpp` 强符号 | C++ 侧强符号覆盖 Fortran 弱符号 |
| 全部文件已转 C++ | `libf2c_common.so` | 唯一定义；`common_blocks.cpp` 中 `extern_only=True` |
| 部分转 C++ + 部分 Fallback | `common_blocks.cpp` 强符号 + Fallback Fortran `.o` | 同第一阶段，强符号覆盖弱符号 |

## 链接顺序要求

```
# 部分转换（推荐顺序）
g++ -o mixed_exe main.o set.o show.o common_blocks.o -lm

# 使用 libf2c_common.so
g++ -o mixed_exe main.o -L. -lf2c_common set.o show.o -lm
```

链接时确保 `common_blocks.o` 或 `-lf2c_common` 在引用它的目标文件之前被扫描，但 GNU ld 对弱符号的处理很宽容，顺序通常不重要。
