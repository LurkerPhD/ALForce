# gap_module_param_unfoldable_initializer_variant — 判别变体

## 否掉的代理修法

base 案例 (`gap_module_param_unfoldable_initializer`) 的**消费方只做内联**:
它引用 `real_exponent_digits` / `max_numeric_str_len` 的地方, 都必须把常量
的**值**内联进自己的翻译单元(具名常量没有链接符号)。于是"只让消费方不再发
裸名"这一代理修法就足以让 base 案例编译并跑对 —— 而模块**自己定义**的那条
`= {}`(值为 0)对象始终没被任何代码读到。

本变体把该对象**读出来**:

| 读法 | 谁读 | 修好前 alforce |
|---|---|---|
| 模块自身的定义 | `show_params`(模块的 `CONTAINS` 子例程, host association) | `F2C_ABI_MODULE(...) = {}` 且名字没导出 ⇒ **编译失败** |
| 跨文件 USE 内联 | `sub.f90`(独立翻译单元) | 裸标识符 ⇒ **编译失败** |

两种读法读的是同一个具名常量, 值必须一致。权威修法 —— "折不出来就把**声明的
表达式**降下来", 两个作用域共用同一条规则(`_param_init_expr_from_decl`)——
使二者一致; 只修消费方的代理修法使二者分裂(模块自己的对象仍是 0)。

## 判别轴的实证

在权威修法上把模块侧的落点临时改回 `= {}`(模拟代理修法), 本变体失败:

```
mod.cpp:35: error: 'real_exponent_digits' was not declared in this scope
mod.cpp:36: error: 'max_numeric_str_len'  was not declared in this scope
```

而 base 案例在同一代理修法下仍然通过 —— 因为它从不读那条对象。

## 与 base 的差别(只此一处)

* `mod.f90`: `PUBLIC :: ... , show_params`, 并多一个 `CONTAINS` 子例程读自己
  的常量;
* `sub.f90`: 开头多一次 `call show_params()`;
* `driver.f90`: **不** `use` 该模块(被转换的模块在混合构建里不产生 `.mod`),
  只调用 `consume_unfoldable_params`。
