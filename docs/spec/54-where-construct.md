# WHERE Construct Support

## 问题描述

`test/where_construct.f90` 使用 Fortran WHERE 构造对数组进行条件赋值。该测试包含三种 WHERE 模式：
1. **WHERE 语句**: `WHERE (mask) assignment` — 单行条件赋值
2. **WHERE 构造 + ELSEWHERE**: 带多个 ELSEWHERE 分支的块结构
3. **嵌套 WHERE**: WHERE 内部嵌套 WHERE

转换前 C++ 编译失败，生成的 C++ 代码完全错误（缺少 WHERE 体且变量重复声明）。

## 修改内容

### 1. Parser (`deepf2c/parser/parser.py`)

- **`parse_statement()`**: 新增 `elif value == "WHERE": return self.parse_where()` 分发
- **`parse_where()`**: 新增方法，处理 WHERE 语句和 WHERE 构造：
  - 解析 `WHERE (mask_expr)` 后，通过检查下一个 token 是否为 EOL 来区分"语句"和"块"
  - WHERE 语句: 在同一行解析后续赋值语句
  - WHERE 构造: 解析主体语句直到 `END WHERE`，支持 `ELSEWHERE (cond)` 和 `ELSEWHERE`
  - 返回 `WhereConstruct` AST 节点

### 2. Code Generator (`deepf2c/codegen/generator.py`)

- **`_emit_statement()`**: 新增 `elif stmt_type == "WhereConstruct": self._emit_where(stmt)` 分发
- **`_emit_where()`**: 新增方法，将 WHERE 构造生成为 for 循环 + if-else 链：
  - 根据数组维度自动计算循环上界
  - 使用 `_f2c_wi` 作为循环变量，1-based 索引以适应 Fortran→C 的索引转换
  - 通过 `_where_make_elementwise()` 将体语句中的数组标识符替换为带下标的访问
  - 支持嵌套: 内层 WHERE 复用外层循环变量，不生成新的 for 循环
- **`_where_find_size()`**: 新增方法，从 mask 表达式中提取第一个数组引用的尺寸
- **`_where_make_elementwise()`**: 新增方法，递归将表达式中的数组标识符替换为 `array_name[_f2c_wi]` 形式

### Generator 实例变量

添加 `_where_depth` 和 `_where_idx_var` 以跟踪 WHERE 嵌套深度和当前循环变量名。

## 生成的 C++ 代码示例

```cpp
// WHERE (a > 0) a = log(a)  →  for 循环 + 条件
for (f2c_integer _f2c_wi = 1; _f2c_wi <= 6; _f2c_wi++) {
    if (a[_f2c_wi - 1] > 0) {
        a[_f2c_wi - 1] = std::log(a[_f2c_wi - 1]);
    }
}

// WHERE + ELSEWHERE (cond) + ELSEWHERE  →  if-else if-else 链
for (f2c_integer _f2c_wi = 1; _f2c_wi <= 6; _f2c_wi++) {
    if (a[_f2c_wi - 1] > 0) {
        b[_f2c_wi - 1] = f2c::pow_int(a[_f2c_wi - 1], 2);
        c[_f2c_wi - 1] = 1.0 / a[_f2c_wi - 1];
    } else if (a[_f2c_wi - 1] < 0) {
        b[_f2c_wi - 1] = -a[_f2c_wi - 1];
        c[_f2c_wi - 1] = -1.0;
    } else {
        b[_f2c_wi - 1] = 0.0;
        c[_f2c_wi - 1] = 0.0;
    }
}

// 嵌套 WHERE: 内层复用外层循环变量，生成嵌套 if
for (f2c_integer _f2c_wi = 1; _f2c_wi <= 6; _f2c_wi++) {
    if (a[_f2c_wi - 1] >= 0) {
        if (a[_f2c_wi - 1] > 1) {
            a[_f2c_wi - 1] *= 10;
        } else {
            a[_f2c_wi - 1] *= 2;
        }
    } else {
        a[_f2c_wi - 1] = -a[_f2c_wi - 1];
    }
}
```

## 文件变更

| 文件 | 变更 |
|------|------|
| `deepf2c/parser/parser.py` | 添加 `parse_where()` 方法；`parse_statement()` 添加 WHERE 分发 |
| `deepf2c/codegen/generator.py` | 添加 `_emit_where()`, `_where_find_size()`, `_where_make_elementwise()` 方法；添加 `_where_depth`, `_where_idx_var` 实例变量 |
| `PROGRESS.md` | `where_construct` 标记为 [x]；统计表更新 |

## 影响状态

**PASS**: `where_construct`
