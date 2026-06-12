# comm_EQ_name: COMMON block 名与变量名冲突 + EQUIVALENCE 别名链

## 问题描述

`test/comm_EQ_name.f` 包含三个相互交织的语言特性：

1. **COMMON 块名与局部变量名相同** — COMMON 块 `/E1/` 和局部整数变量 `E1` 共享名字
2. **EQUIVALENCE 链接 COMMON 与非 COMMON 变量** — `A(1,1)` (COMMON 数组) 与 `EQUIV(12)` 局部数组通过 `EQUIVALENCE` 关联
3. **EQUIVALENCE 别名链** — 局部标量 `E1` 再通过 `EQUIVALENCE` 关联到 `EQUIV(1)`

```fortran
SUBROUTINE sub
  COMMON /E1/ A(6,2),kera
  INTEGER A,B
  INTEGER EQUIV(12)
  EQUIVALENCE (A(1,1),EQUIV(1))
  INTEGER E1
  EQUIVALENCE (E1,EQUIV(1))
  ...
  B = E1
  ...
```

## 根因分析

### 根因一: 词法分析器 `_find_keyword_split` 误拆分标识符

`EQUIV` 被词法分析器拆分为 `EQ` (Fortran 运算符关键字) + `UIV` (独立标识符)，导致：
- 声明 `INTEGER EQUIV(12)` 被解析为 `INTEGER eq, UIV(12)` — 产生两个变量
- EQUIVALENCE 语句中 `EQUIV(1)` 被解析为对 `UIV(1)` 的引用

拆分在 `lexer/lexer.py` 的 `_find_keyword_split()` 中触发：`EQ` 是 Fortran 关键字，系统认为 `EQUIV` 是 `EQ` 关键字与 `UIV` 标识符的续行拼接产物。

### 根因二: `_emit_equivalence_refs` 对 COMMON 数组使用多维下标

COMMON 变量 `A(6,2)` 在 C++ 中表示为 `common_arr<f2c_integer, 12>` (一维扁平数组)，
但 EQUIVALENCE 别名生成代码使用 Fortran 多维下标 `&a[(1-1)-(1-1)][(1-1)-0]` 计算
指针偏移量，引用不存在的 `a[0][0]` 导致编译错误。

### 根因三: EQUIVALENCE 别名声明顺序错误

`equiv_map` 中包含 `e1 → equiv` 和 `equiv → a` 两条映射。代码按字母序
(`sorted(equiv_map)`) 发射声明，导致 `e1 = equiv[0]` 出现在 `equiv = &a[0]`
之前，引发 "not declared in this scope" 编译错误。

## 修改内容

### 1. `deepf2c/lexer/lexer.py` — 防止运算符关键字拆分标识符

```python
_OPERATOR_KEYWORDS = {"EQ", "NE", "LT", "LE", "GT", "GE",
                      "NOT", "AND", "OR", "EQV", "NEQV"}
```

在 `_find_keyword_split()` 中新增排除集合 `_OPERATOR_KEYWORDS`，这些 Fortran
逻辑/关系运算符关键字（2-4 字符）不应用于拆分标识符，因为它们经常作为变量名前缀
出现（如 `equiv`、`anderson`、`origin`、`equal`）。

### 2. `deepf2c/codegen/generator.py` — 保存 COMMON 变量维度信息

在 `_emit_common_refs()` 中新增：

```python
self._common_var_dims_resolved = var_dims_resolved
```

用于后续 EQUIVALENCE 别名生成时查询 COMMON 数组的解析后维度。

### 3. `deepf2c/codegen/generator.py` — 列主序展平下标

修改 `_emit_equivalence_refs()` 中 COMMON 数组别名的下标生成逻辑。
当目标基变量是 COMMON 数组且索引为多维时（如 `A(1,1)`），使用 Fortran
列主序（column-major）展平公式计算一维偏移量：

```
flat_idx = Σ_k (idx[k] - lb[k]) × Π_{j<k} dim[j]
```

其中 `idx[k]` 为 Fortran 1-based 索引，`lb[k]` 为对应维度的下界，`dim[j]`
为解析后的维度大小。

生成的 C++ 代码：
```cpp
// 修改前 (编译错误): &a[(1-1)-(1-1)][(1-1)-0]
// 修改后 (正确):     &a[(((1) - 1) + ((1) - 1) * 6) - (((1) - 1))]
//                    = &a[0]
```

### 4. `deepf2c/codegen/generator.py` — EQUIVALENCE 别名拓补排序

EQUIVALENCE 别名之间可能存在依赖关系（如 `e1 → equiv → a`），需要按
拓补序发射声明以确保基变量先于依赖变量声明。

修改 `_emit_equivalence_refs()` 排序策略：从词法序改为按依赖层级排序，
基变量不在 `equiv_map` 中的优先级更高（先发射）。

## 影响

| 状态 | 说明 |
|------|------|
| `comm_EQ_name` | FAIL (build) → **PASS** |
| `common_equivalence_simple_5` | FAIL (build) → DIFF (构建成功，输出待修正) |
| 其他 COMMON/EQUIVALENCE 测试 | 无回归 |

- 词法分析器修改对 `EQ`、`NE`、`AND`、`OR` 等运算符关键字开始的标识符均有效
- COMMON 数组展平修正对所有涉及多维 COMMON 数组的 EQUIVALENCE 别名有效
