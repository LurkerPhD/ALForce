# DeepF2C — CLI / API / CMake 接口

## 1. 命令行接口

```bash
# 基本用法
python pipeline.py <路径...>

# 示例
python pipeline.py src/myfile.f              # 单个 Fortran 文件
python pipeline.py src/file1.f file2.f90     # 多个文件
python pipeline.py src/                      # 整个目录（递归）
python pipeline.py -c config.json            # JSON 配置文件
```

## 2. 输入路径类型识别

```
输入路径
  ├── 以 .json 结尾    → JSON 配置文件模式（解析 "f": [...]）
  ├── 已存在的目录      → 目录模式（递归搜索 *.f, *.f90 等）
  ├── 包含通配符        → Glob 模式（按 shell glob 展开）
  └── 其他              → 单文件模式
```

## 3. JSON 配置文件

```json
{
    "f": ["src/main.f", "src/sub1.f", "lib/utils.f"],
    "output_dir": "generated/",
    "target": {
        "platform": "linux",
        "fortran_compiler": "ifort",
        "cpp_compiler": "g++",
        "cpp_standard": "c++17"
    },
    "naming": {
        "case": "lower",
        "suffix": "_"
    },
    "options": {
        "generate_cmake": true,
        "keep_comments": true,
        "warn_arg_mismatch": true
    }
}
```

### 配置项说明

| 字段 | 类型 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| `f` | `string[]` | ✅ | — | Fortran 源文件列表 |
| `output_dir` | `string` | ❌ | `f2c_output/` | 输出目录 |
| `target.platform` | `string` | ❌ | `linux` | `linux` / `windows` |
| `target.fortran_compiler` | `string` | ❌ | `gfortran` | `gfortran` / `ifort` |
| `target.cpp_compiler` | `string` | ❌ | `g++` | `g++` / `icpc` / `clang++` |
| `target.cpp_standard` | `string` | ❌ | `c++17` | C++ 标准版本 |
| `naming.case` | `string` | ❌ | `lower` | `lower` / `upper` / `as_is` |
| `naming.suffix` | `string` | ❌ | `_` | `_` / `__` / `""` |
| `options.generate_cmake` | `bool` | ❌ | `true` | 生成 CMakeLists.txt |
| `options.keep_comments` | `bool` | ❌ | `true` | 保留注释 |
| `options.warn_arg_mismatch` | `bool` | ❌ | `true` | 参数不吻合警告 |

## 4. Python API

```python
from deepf2c.pipeline import run_pipeline
from deepf2c.codegen.generator import CppGenerator
from deepf2c.pipeline_utils import collect_fortran_files, read_json, write_json

# 发现文件
files = collect_fortran_files(["src/", "extra/file.f"])

# 运行单步骤
from deepf2c.steps import step3_parse
# 或通过 subprocess:
# python steps/step3_parse.py --work-dir .f2c_work/

# 运行全管线
import subprocess
subprocess.run([sys.executable, "deepf2c/pipeline.py", "src/",
                "--work-dir", ".f2c_work/", "--output-dir", "output/"])
```

## 5. 输出文件结构

```
f2c_output/
├── common_blocks.h         # 全局 COMMON 块声明 (extern struct)
├── common_blocks.cpp       # BLOCK DATA 初始化 + 变量定义
├── abi_config.h            # ABI 配置宏、f2c_complex_* 类型、f2c_sign 等辅助函数
├── column_major.h          # 列主序数组访问宏 F2C_IDX2 / F2C_IDX3
├── <filename>.cpp          # 每个 Fortran 源文件 → 一个 C++ 文件
├── <filename>.h            # 对应的头文件（含 extern "C" 声明）
├── CMakeLists.txt          # 构建配置
└── f2c_report.json         # 转换报告
```

## 6. CMake 构建集成

### 6.1 生成的 CMakeLists.txt 结构

```cmake
cmake_minimum_required(VERSION 3.16)
project(deepf2c_output LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)

# 共享的 C++ 源文件
set(COMMON_SRCS common_blocks.cpp)

# 每个转换后的文件作为一个可执行目标
add_executable(my_module_ main.cpp sub1.cpp ${COMMON_SRCS})
target_include_directories(my_module_ PRIVATE ${CMAKE_SOURCE_DIR})
target_link_libraries(my_module_ m)
```

### 6.2 与父项目集成

```cmake
# 父项目的 CMakeLists.txt 中
add_subdirectory(f2c_output)

# 链接生成的代码
target_link_libraries(my_app PRIVATE my_module_)
```

### 6.3 测试框架的 CMake

`run.py` 为每个测试案例生成两个 CMake target：

```cmake
# test/add_reals.f →
add_executable(f2c_add_reals_fortran "test/add_reals.f")

# test/multi_common/ (多文件) →
add_executable(f2c_multi_common_fortran
    "test/multi_common/main.f"
    "test/multi_common/set.f"
    "test/multi_common/show.f")

add_executable(f2c_multi_common_cpp
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/set.cpp"
    "${GEN_DIR}/show.cpp"
    "${GEN_DIR}/common_blocks.cpp")
target_include_directories(f2c_multi_common_cpp PRIVATE "${GEN_DIR}")
target_link_libraries(f2c_multi_common_cpp m)
```

## 7. 转换报告格式

```json
{
    "version": "0.1.0",
    "timestamp": "2026-06-08T12:00:00Z",
    "config": {
        "platform": "linux",
        "fortran_compiler": "ifort",
        "cpp_compiler": "g++"
    },
    "summary": {
        "total_files": 15,
        "converted": 14,
        "failed": 1,
        "warnings": 23
    },
    "files": [
        {
            "input": "src/main.f",
            "output": "f2c_output/main.cpp",
            "header": "f2c_output/main.h",
            "status": "ok",
            "warnings": ["arg_mismatch: line 42"]
        }
    ],
    "common_blocks": [
        {
            "name": "shared_data",
            "symbol": "shared_data_",
            "size_bytes": 12,
            "members": [
                {"name": "x", "type": "float", "offset": 0},
                {"name": "y", "type": "float", "offset": 4},
                {"name": "n", "type": "int32_t", "offset": 8}
            ],
            "files": ["src/main.f", "src/utils.f"]
        }
    ]
}
```

## 8. 中间文件目录（供调试）

```
.f2c_work/
├── manifest.json       # S1: 文件清单
├── preproc.json        # S2: 预处理结果
├── parse.json          # S3: AST
├── analyze.json        # S4: 符号表 + COMMON 合并
├── transform.json      # S5: C++ AST
├── generate.json       # S6: 生成文件清单
├── f2c_report.json     # S7: 最终报告
├── cache/              # 增量缓存 (SHA256)
└── logs/               # 每步骤日志
```
