# character_assign_star2: CHARACTER*N PARAMETER with star placement variants

## 问题描述

测试用例 `test/character_assign_star2.f` 在 Pipeline 转换阶段（convert）失败。Fortran 代码如下：

```fortran
PROGRAM main
  CHARACTER *5 CONST_STR1 
  PARAMETER (CONST_STR1 = 'helLo')
  CHARACTER CONST_STR2*5
  PARAMETER (CONST_STR2 = 'worLd')

  WRITE(*,*) CONST_STR1
  WRITE(*,*) CONST_STR2
END
```

两种 `CHARACTER*N` 的参数声明写法：
- `CHARACTER *5 name` — 星号在类型关键字之后、变量名之前
- `CHARACTER name*5` — 星号在变量名之后

这两种都是合法的 Fortran 固定格式语法，用于声明带有显式长度的字符参数常量。

## 问题定位

测试用例原本在 Pipeline 转换阶段失败。问题在于 `CHARACTER*N` 参数常量声明的两种语法的支持不完整。依赖的解析器和符号表处理在之前的迭代中已修复（commit `1e7ba0c` — handle CHARACTER PARAMETER values in `_build_common_block_info`），使得本用例可以正确转换。

## 相关修改（历史）

### `deepf2c/parser/parser.py`
### `deepf2c/semantic/analyzer.py`
### `deepf2c/codegen/generator.py`

在之前的开发迭代中，三处模块已添加对以下两种 `CHARACTER*N` 参数声明语法的完整支持：

1. `CHARACTER *5 name / PARAMETER (name = 'val')` — 星号在类型关键字之后
2. `CHARACTER name*5 / PARAMETER (name = 'val')` — 星号在变量名之后

## 生成代码效果

```cpp
// character_assign_star2.cpp
f2c::fstring<5> const_str1 = "helLo";
f2c::fstring<5> const_str2 = "worLd";
f2c::write(6), const_str1;
f2c::write(6), const_str2;
// 正确声明 CHARACTER*5 参数常量并输出
```

## 影响范围

- 仅影响包含 `CHARACTER*N` 参数声明的测试用例（两种星号放置语法）
- 不会影响其他已有 PASS 测试
- 相关类似案例 `character_assign_star1` 因编译器限制保留在黑名单中

## 状态

- ✅ `character_assign_star2` — PASS（Fortran 编译 ✓ → 转换 ✓ → C++ 编译 ✓ → 输出对比 ✓）
