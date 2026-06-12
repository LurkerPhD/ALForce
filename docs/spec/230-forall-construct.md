# forall_construct: 支持 FORALL 语句和 FORALL 结构体

## 问题描述

测试用例 `test/forall_construct.f90` 使用了 Fortran 90 的 `FORALL` 构造，包括：
- 简单 FORALL 语句：`forall(i=1:5) a(i) = real(i*i)`
- 多维索引 FORALL：`forall(i=1:3, j=1:3) mat(i,j) = real(i+j)`
- 带掩码的 FORALL：`forall(i=1:5, a(i)==0.0) a(i) = real(i*10)`
- 带步长的 FORALL：`forall(i=1:9:2) b(i) = real(i)`
- FORALL 块（多条语句）：`forall(i=1:5) ... end forall`
- 计算索引的 FORALL：`forall(i=1:4) a(idx(i)) = real(i*100)`

预期行为：生成嵌套 for 循环，与 Fortran FORALL 语义一致，输出与 ifort 一致。

但 FORALL 构造在解析器（parser）和代码生成器（codegen）中完全没有实现：
- 解析器遇到 `FORALL` 关键字后静默跳过所有语句
- 代码生成器不认识 `ForallConstruct` 节点类型
- 变量收集阶段也不处理 `ForallConstruct` 体中的语句

这导致 FORALL 体中的数组变量 `a`, `b` 未被声明，`idx` 类型错误，且生成重复的 `main` 函数。

## 问题分析及修改

### 问题一：解析器缺少 `parse_forall()` 方法

#### 问题定位

`deepf2c/parser/parser.py` 中 `parse_statement()` 的 `elif` 链（line 1314-1326）包含 `WHERE`, `SELECT`, `WRITE`, `READ` 等关键字，但 `FORALL` 不在其中，进入 `else` 分支被静默跳过。

#### 修复

1. 在 `parse_statement()` 的 `elif value == "WHERE"` 后添加 `elif value == "FORALL": return self.parse_forall()`
2. 实现 `parse_forall()` 方法，遵循 `parse_where()` 的模式：
   - 解析 `FORALL (...)` 括号中的索引三元组 `var=start:end[:step]`
   - 区分 `FORALL` 语句（单行赋值）和 `FORALL` 结构体（多行，以 `END FORALL` 结束）
   - 剩余的表达式作为掩码条件
   - 返回 `ForallConstruct` AST 节点

### 问题二：代码生成器缺少 `_emit_forall()` 方法

#### 问题定位

`deepf2c/codegen/generator.py` 的 `_emit_statement()` 方法（line 5262-5319）通过 `__type__` 分发到不同的 `_emit_*` 方法，但未处理 `"ForallConstruct"`。

#### 修复

1. 在 `_emit_statement()` 的 `elif stmt_type == "WhereConstruct"` 后添加 `elif stmt_type == "ForallConstruct": self._emit_forall(stmt)`
2. 实现 `_emit_forall()` 方法：
   - 为每个索引三元组生成嵌套的 `for (f2c_integer var = start; var <= end; var += step) { ... }` 循环
   - 如果存在掩码，在循环体内包裹 `if (mask) { ... }`
   - 循环体内发射 FORALL 体中的语句

### 问题三：变量收集阶段未处理 ForallConstruct

#### 问题定位

`deepf2c/codegen/generator.py` 的 `_collect_stmt_names()` 方法遍历所有语句以收集未声明的变量名称，但未处理 `"ForallConstruct"` 类型，导致 FORALL 体中的变量（如 `a`, `b`）未被识别。

#### 修复

在 `_collect_stmt_names()` 的 `DoLoop` 处理之后添加 `ForallConstruct` 处理：
- 将 FORALL 索引变量加入 `_do_vars`（与 DO 循环相同，避免重复声明）
- 收集掩码表达式中的变量名
- 递归收集 FORALL 体语句中的变量名

## 影响范围

- `deepf2c/parser/parser.py`: 添加 `parse_forall()` 方法 + 关键字分发
- `deepf2c/codegen/generator.py`: 添加 `_emit_forall()` 方法 + 分发 + 变量收集

## 状态

- [x] forall_construct PASS (ifort + gfortran)
