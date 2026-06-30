# F2C_COMMON 改用逗号运算符链式绑定

## 问题描述

生成的 C++ 代码中，`F2C_COMMON` 宏将 COMMON 块名称和变量列表全部放在宏参数中：
```c
F2C_COMMON(com, num, val);
```

这种方式不够直观，且宏使用可变参数模板，语法上不够统一。希望改为使用 C++ 逗号运算符链式绑定的风格：
```c
F2C_COMMON(com), num, val;
```

## 修改

### `src/runtime/common.h`
- 新增 `common_binder` 结构体，包含 `_base`（COMMON 缓冲区指针）和 `_offset`（当前偏移量）
- `common_binder::operator,(T& var)` 模板函数对每个变量调用其 `_bind()` 方法，然后返回 `*this` 以支持链式调用
- 移除旧的 `common_bind_vars` 递归模板函数
- 将 `F2C_COMMON` 宏从带可变参数的 `F2C_COMMON(block, ...)` 改为仅接受 block 名：
  ```cpp
  #define F2C_COMMON(block) (f2c::common_binder(block##_))
  ```
- 外层的括号防止 C++ 最棘手的解析（most vexing parse）将表达式误解析为声明

### `src/codegen/generator.py`
- 生成 `F2C_COMMON({bname.lower()}), {var_list};` 代替原先的 `F2C_COMMON({bname.lower()}, {var_list});`

## 效果

| 修改前 | 修改后 |
|--------|--------|
| `F2C_COMMON(com, num);` | `F2C_COMMON(com), num;` |
| `F2C_COMMON(com, num, val);` | `F2C_COMMON(com), num, val;` |
| `F2C_COMMON(marc_feature, iversion, ifeat, ifeat2);` | `F2C_COMMON(marc_feature), iversion, ifeat, ifeat2;` |
