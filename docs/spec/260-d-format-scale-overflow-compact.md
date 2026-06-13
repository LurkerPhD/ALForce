# fix: D format scaling, overflow, compact output — `write_fmt_double.f`

## 问题描述

`test/write_fmt_double.f` 测试 Fortran D 格式（`Dw.d`）的各种特性：缩放因子（kP）、大指数（>99）、紧凑输出（去掉前导零）、过宽检测（填满星号）。

运行 `python3 run.py write_fmt_double --int8 --real8 --fc ifort` 显示 DIFF。

主要差异：
1. **负缩放因子溢出检测不对**：`-3p,d10.3` 本应填星号（ifort 行为），但 C++ 输出了 `0.000D+04`
2. **零值未检测缩放因子溢出**：`5p,d10.3` 对 val=0 应填星号，但 C++ 输出了 `0.000D+00`
3. **大指数（≥100）未去掉指数字母**：`d15.3` 对 `0.123D+100` 应输出 `0.123+100`
4. **紧凑格式缺失**：`d6.1` 对 val=0 应输出 `.0D+00`，但 C++ 输出 `******`
5. **大正数缩放因子浮点精度丢失**：`20p,d30.23` 对 `-1.0/2097152.0` 输出整数部分末尾有噪声

## 修改方案

修改 `deepf2c/runtime/write.h` 中的 `fortran_e_format()` 函数：

1. **溢出检测顺序调整**：将缩放因子溢出检测移至零值处理之前
2. **负缩放溢出条件放宽**：从 `|P| >= d+1` 改为 `|P| >= d`（匹配 ifort）
3. **大指数处理**：当 `|e_val| >= 100` 时，去掉指数字母（D/E），使用3位指数
4. **紧凑格式**：当标准格式 `0.ddd` 超出宽度时，尝试去掉前导零的格式 `.ddd`（含负数 `-.ddd`）
5. **零值紧凑格式**：零值输出超出宽度时，尝试 `.000...` 紧凑格式
6. **正缩放因子字符串处理**：对大正数缩放因子（>10^15），改用字符串操作而非 `double` 乘法，避免浮点精度丢失
7. **effective_decimals==0 时无小数**：当有效小数位数为 0 时，不追加多余的 `0`

## 变更文件

| 文件 | 变更 |
|------|------|
| `deepf2c/runtime/write.h` | 重写 `fortran_e_format()` 函数，修复上述所有问题 |
| `PROGRESS.md` | `write_fmt_double` 标记为 PASS（`[x]`），调整统计表 |
| `docs/spec/260-d-format-scale-overflow-compact.md` | 本文档 |

## 测试结果

```
$ python3 run.py write_fmt_double --int8 --real8 --fc ifort --clean
...
[1/1] PASS write_fmt_double
```

回归测试：write_double / write / write_1 / add_reals / array_ops 等仍保持 PASS，formats / write_format 保持原有 DIFF（与本次修改无关）。
