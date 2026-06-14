# fix: formats — D/Z/Iw.d format fixes

## 问题描述

`test/formats.f` 包含多种 Fortran 格式测试用例，C++ 转换后存在三个格式问题：

1. **D 格式** — 应使用 `D` 作为指数符号，但输出为 `E`
2. **I 格式精度** — `Iw.d` 格式（如 `I9.2`）未对数值进行前导零填充
3. **Z 格式** — 十六进制输出被格式化为十进制（如 `20` 应输出 `14`）

Fortran (ifort) 输出：
```
 0.60D+01
       06
14
0015
```

C++ (错误) 输出：
```
 0.60E+01
        6
20
  21
```

## 修改方案

### 1. D 格式 — 指数符号修复

`deepf2c/runtime/write.h` 中 `write_one_fmt` 的 E/D/ES/EN 格式处理分支，将固定使用 `'E'` 改为根据 `fmt_spec[1]` 判断：D 格式使用 `'D'`，其他格式（E/ES/EN）使用 `'E'`。

### 2. Z 格式 — 十六进制输出

Z 格式在 `fortran_format_to_printf` 中原先生成 `%X` printf 格式串，但整数值经过 `_write_fortran_int` 处理，该函数使用 `std::to_string` 始终输出十进制。

修改：
- `fortran_format_to_printf` 中 Z 格式改为生成 `\x01Z` 自定义标记（类似 E/D/G 格式的做法）
- `write_one_fmt` 中新增 `\x01Z` 标记处理分支，使用 `snprintf` 以 `%X` 格式输出十六进制，并进行宽度溢出检查

### 3. I 格式精度

`_write_fortran_int` 函数忽略格式中的精度部分（`.d`），未做前导零填充。

修改：解析格式串中的精度 `d`，使用 `%lld` 类型安全的 printf 格式（将值转为 `long long`），由 `snprintf` 处理宽度、精度、零填充和右对齐。

## 变更文件

| 文件 | 变更说明 |
|------|----------|
| `deepf2c/runtime/write.h` | D格式指数符号修正、Z格式十六进制输出、I格式精度零填充 |

## 测试结果

```
$ python3 run.py formats --int8 --real8 --clean
...
Phase 4: Run & compare (1 tests)
    [1/1] PASS formats
```

回归测试（647 tests）：无新回归。`function_no_arg` 是已有未通过案例。
```
Phase 4: 运行对比   637   12   1   624
```
