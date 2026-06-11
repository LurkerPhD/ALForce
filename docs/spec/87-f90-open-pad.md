# Fix: `f90_open_pad` — Missing Input File and `pad` Specifier Support

## 问题描述

`test/f90_open_pad.f90` 是一个 F90 自由格式测试用例，使用 Open 语句的 `PAD='YES'` 选项从文件读取短行数据（读取时自动用空格填充到声明长度）。

转化后的 C++ 代码存在两个问题：

1. **输入文件缺失**：Fortran 代码中 `file='../input_file_sample/input.txt'` 指向的输入文件 `input_file_sample/input.txt` 不存在，导致 Fortran 运行时崩溃（`status='old'` 要求文件必须存在），无法与 C++ 版本对比输出。
2. **pad 说明符被丢弃**：生成的 C++ OPEN 调用中缺少 `.pad("yes")` 链式调用，`pad` 参数被静默忽略。

## 修复方案

### 1. 创建输入文件

在项目根目录创建 `input_file_sample/input.txt`，内容为三行不同长度的测试数据：
```
ab
cde
fghij
```

该路径从可执行文件的工作目录（`build_test/`）使用 `../` 上溯到项目根目录得到。

### 2. 修改文件：`deepf2c/codegen/generator.py`

在 OPEN 语句生成部分（约 L4789）添加 `pad` 到 `.pad()` 的映射：

```python
if stmt.get("pad", ""): parts.append(f'.pad("{stmt["pad"]}")')
```

### 3. 修改文件：`deepf2c/runtime/io.h`

在 `open_builder` 结构体中添加：

- 成员变量 `const char* pad_ = nullptr;`
- 方法 `open_builder& pad(const char* p) { pad_ = p; return *this; }`
- 在析构函数调用 `units().open_unit(...)` 时传递 `pad_` 参数

### 4. 修改文件：`deepf2c/runtime/unit_manager.h`

- `UnitInfo` 结构体添加成员 `std::string pad;`（用于存储 YES/NO）
- `open_unit()` 方法添加参数 `const char* pad = nullptr`
- 在 `UnitInfo` 初始化中添加 `if (pad) info.pad = pad;`

## 影响范围

- 仅影响包含 `PAD=` 说明符的 OPEN 语句
- 生成的 C++ OPEN 调用现在包含 `.pad("yes")` 或 `.pad("no")` 链式调用
- 不影响其他 OPEN 参数（`blank`/`delim`/`action` 等）
- 不影响 `read_iostat_from_file`、`open_write_read_2` 等未使用 PAD 的测试
