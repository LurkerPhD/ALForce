# OPTIONAL Argument Support

## 问题

`test/optional_arg.f90` 使用 Fortran `OPTIONAL` 参数和 `PRESENT()` 内建函数。生成的 C++ 代码无法编译，因为：
1. `PRESENT()` 未在 runtime 中定义 → C++ 链接/编译失败
2. 调用省略可选参数时传的是零初始化临时变量地址，而非 `nullptr`
3. OPTIONAL 参数在函数体内直接解引用，即使参数为 null 也会崩溃

## 修改方案

### 1. 解析器 (parser.py) 改进

在 `parse_declaration()` 中捕获 `OPTIONAL`、`POINTER`、`TARGET` 和 `INTENT` 属性到 `Declaration.attributes` 列表中。

**文件**: `deepf2c/parser/parser.py`
- 在属性解析循环中新增 `elif attr_upper == "OPTIONAL": captured_attrs.append(attr_upper)` 等

### 2. 运行时 (runtime) 改进

新增 `present_()` 函数，检查 `void*` 是否为非空。gfortran ABI 中省略的可选参数传递 null 指针。

**文件**: `deepf2c/runtime/common.h`
```cpp
inline bool present_(const void* p) { return p != nullptr; }
```

### 3. 内建函数映射 (ast_nodes.py)

将 `"PRESENT"` 加入 `FORTRAN_INTRINSIC_TO_C` 映射表。

### 4. 代码生成器 (generator.py) 改进

核心改动分为四个方面:

#### a. 参数可选性追踪
- 新增 `_optional_params: Set[str]` 和 `_optional_param_ptrs: Dict[str, str]` 追踪当前作用域的可选参数
- 在向前声明阶段（处理 `_subroutine_params` 时），扫描 Declaration 节点的 `attributes` 列表，若有 `"OPTIONAL"` 则在参数 dict 中标记 `"is_optional": True`

#### b. 函数体 cast 行生成
- 可选参数生成**指针** cast 而非引用 cast：
  ```cpp
  f2c_real* y = static_cast<f2c_real*>(_p_y);  // 可选参数 → 指针
  f2c_real& x = *static_cast<f2c_real*>(_p_x);  // 必需参数 → 引用
  ```
- 在 `_expr_str()` 中，可选参数标识符自动解引用为 `*y`

#### c. PRESENT() 内建函数特殊处理
- 在 `_expr_str()` 中识别 `PRESENT` 函数调用，生成 `present_(_p_<param>)` 直接检查 void* 指针，而非 `present_(*y)` 检查解引用后的值

#### d. 调用站点处理
- 当省略的参数对应被调用函数的 OPTIONAL 参数时，传递 `nullptr` 而非 `&_f2c_missing_X`

## 涉及文件

| 文件 | 修改类型 |
|------|----------|
| `deepf2c/parser/parser.py` | 修改：捕获 OPTIONAL 等属性 |
| `deepf2c/runtime/common.h` | 修改：新增 `present_()` 函数 |
| `deepf2c/ast_nodes.py` | 修改：新增 `"PRESENT"` 映射 |
| `deepf2c/codegen/generator.py` | 修改：可选参数追踪、指针 cast、PRESENT 特殊处理、nullptr 传递 |

## 影响

- 新增 PASS: `optional_arg`
- C++编译失败(build) 从 37 降为 36
- PASS 从 301 增至 302
