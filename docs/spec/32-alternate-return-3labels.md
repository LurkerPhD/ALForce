# 交替返回多标签支持

## 概述

支持子程序带多个交替返回标签（`alternate return`），如 `subroutine sub3(num, *, *, *)`。测试验证：
- 多个交替返回同时正确的跳转
- 正常返回（不命中任何交替返回）
- 交替返回与常规 CALL 语句的互操作

## 语法

```fortran
! 带 3 个交替返回标签的子程序
subroutine sub3(num, *, *, *)
  if (num .eq. 1) return 1
  if (num .eq. 2) return 2
  if (num .eq. 3) return 3
  return
end

! 调用时使用 *label 语法
call sub3(num, *11, *22, *33)
```

## 语义

- 子程序形参中的 `*` 表示交替返回标签
- `return N` 表示交替返回到第 N 个标签
- 普通 `return` 表示正常返回（不跳转到任何交替返回标签）
- 调用处的 `*label` 将标签绑定到对应参数位置
- 多个交替返回独立互不干扰，按位置匹配

## 转换规则

### 形参 `*` → `int* _ret_label_N`

每个交替返回生成一个独立的 `int* _ret_label_N` 参数，`N` 从 0 开始计数。

```cpp
void SUB3(void* _p_num, int* _ret_label_0, int* _ret_label_1, int* _ret_label_2);
```

### `return N` → `*_ret_label_N = N; return;`

交替返回被转换为设置对应标签变量后 return。

### `call sub3(num, *11, *22, *33)` → 临时变量 + 条件 goto

```cpp
int _alt_ret_0_0 = 0;
int _alt_ret_1_1 = 0;
int _alt_ret_2_2 = 0;
SUB3(&num, &_alt_ret_0_0, &_alt_ret_1_1, &_alt_ret_2_2);
if (_alt_ret_0_0) goto label_11;
if (_alt_ret_1_1) goto label_22;
if (_alt_ret_2_2) goto label_33;
```

## 实现文件

- `parser/parser.py`：解析 `*` 形参为 `AltReturnParam` 节点；解析 `*label` 调用语法
- `codegen/generator.py`：生成 `int* _ret_label_N` 参数、`_alt_ret_N_<label>` 临时变量、条件 goto 控制流
- `semantic/analyzer.py`：跟踪交替返回参数类型信息

## 测试案例

- `test/alternate_return_3labels.f`：3 个交替返回标签
- `test/alternate_return_mixed.f`：交替返回 + 普通参数混合
- `test/alter_return_in_entry.f`：ENTRY + 交替返回组合
