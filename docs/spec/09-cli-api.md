# DeepF2C — CLI / API / CMake 接口

## 1. 命令行接口

```bash
# 基本用法
python pipeline.py <路径...>

# 项目模式
python pipeline.py --project /path/to/project           # 自动扫描目录
python pipeline.py --project /path --manifest m.json    # 使用已有清单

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

## 3. JSON 配置文件 / manifest.json

支持两种 JSON 格式：传统 config（`{"f": [...], ...}`）和项目清单（manifest.json）。

### manifest.json 格式（仅含文件列表）

```json
{"f": ["src/main.f", "lib/sub.f"], "f90": ["mod/types.f90"]}
```

### Manifest format vs config format

管道通过 `is_manifest()` 启发式判断文件格式：

| 格式 | 键 | 检测方式 |
|------|-----|---------|
| manifest.json | 仅 `f` + `f90` | `set(config.keys()) <= {"f", "f90"}` |
| 传统 config | `f` + 其他配置键 | 有额外键 |

```python
from deepf2c.pipeline_utils import is_manifest

config = {"f": ["src/main.f"], "f90": ["mod/types.f90"]}
is_manifest(config)  # → True

config = {"f": ["src/main.f"], "target": {"platform": "linux"}}
is_manifest(config)  # → False
```

manifest 模式下文件路径解析规则：
- `--project ROOT --manifest m.json` → 相对于 `ROOT`
- `--manifest m.json`（无 `--project`）→ 相对于 `m.json` 所在目录
- `--config config.json`（manifest 格式）→ 相对于 `config.json` 所在目录

### 传统 config 格式（含配置选项）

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
| `options.generate_cmake` | `bool` | ❌ | `true` | 配置字段保留；当前管线生成器不直接输出 CMakeLists.txt |
| `options.keep_comments` | `bool` | ❌ | `true` | 保留注释 |
| `options.warn_arg_mismatch` | `bool` | ❌ | `true` | 参数不吻合警告 |

## 4. Python API

```python
from deepf2c.pipeline import run_pipeline
from deepf2c.codegen.generator import CppGenerator
from deepf2c.pipeline_utils import collect_fortran_files, read_json, write_json
from deepf2c.pipeline_utils import scan_project, load_manifest

# 发现文件
files = collect_fortran_files(["src/", "extra/file.f"])

# 扫描项目目录（manifest 模式）
manifest = scan_project("/path/to/project")
# → {"f": ["src/main.f", ...], "f90": ["mod/types.f90", ...]}

# 加载 manifest.json
paths = load_manifest("manifest.json", root="/path/to/project")
# → ["/path/to/project/src/main.f", ...]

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
├── common_blocks.h         # 有 COMMON 块时生成：全局 COMMON 块声明
├── common_blocks.cpp       # 有 COMMON 块时生成：COMMON 块定义
├── <filename>.cpp          # 每个 Fortran 源文件 → 一个 C++ 文件
├── <filename>.h            # 对应的头文件（含 extern "C" 声明）
├── runtime/                # S6 从 deepf2c/runtime 复制的运行时头文件
└── f2c_report.json         # 转换报告
```

当前生成器不直接写 `CMakeLists.txt`、`abi_config.h` 或 `column_major.h`；类型配置宏、列主序宏和运行时类型位于 `runtime/common.h`，并由生成的 `.cpp` 通过 `#include "runtime/common.h"` 引入。

## 6. 测试运行器 `run.py`

### 6.1 架构

`run.py` 采用 **5 阶段混合 Python/CMake** 架构：

| Phase | 描述 | 执行方 |
|-------|------|--------|
| 1 | CMake configure | cmake |
| 2 | Build Fortran (逐个 cmake --build) | cmake |
| 3 | Convert Fortran → C++ | Python (run.py 直接调用 run_pipeline.py) |
| 4 | Build C++ (逐个 cmake --build) | cmake |
| 5 | Run & compare | Python |

Convert 不再作为 cmake target，由 run.py 直接管理，支持顺序流式输出或并行 `ThreadPoolExecutor`。

### 6.2 命令行参数

```bash
python run.py [names...] [-j N] [--filter PAT] [--run MODE] [--int8] [--real8] [--gfortran] [--clean]
```

| 参数 | 说明 |
|------|------|
| `names` | 指定测试名（默认全部） |
| `-j N` / `--jobs N` | 并行度（Phase 2/4 逐个 `cmake --build -jN`，Phase 3 `ThreadPoolExecutor`） |
| `--filter PAT` | 按名称子串过滤 |
| `--run both/fort/cpp` | both=对比模式, fort/cpp=只运行并打印输出 |
| `--int8` / `--real8` | Fortran 编译参数 |
| `--gfortran` | gfortran `_` 后缀模式 |
| `--clean` | 运行前删除 `build_test/` |

### 6.3 生成结构

```
build_test/
├── test_run.log           # 日志（带 [HH:MM:SS] 时间戳）
├── fort_exe/              # Fortran 可执行文件
├── cpp_exe/               # C++ 可执行文件
├── gen/<name>/            # 转换产物
└── work/<name>/           # 管线中间文件
```

### 6.4 输出格式

所有 phase 遵循统一格式：标题含案例数 → SKIP 行集中顶部 → 逐项 `[i/n]` 结果 → 小结（成功/失败/跳过 + total），总和始终等于总案例数。子进程输出仅写日志不刷屏。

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
        "total_files": 30,
        "converted": 30,
        "failed": 0,
        "warnings": 2
    },
    "files": [],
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

当前 `step7_package.py` 的 `files` 字段暂为空列表；输出文件清单记录在 `.f2c_work/generate.json` 的 `outputs` 中。

## 8. 中间文件目录（供调试）

```
.f2c_work/
├── manifest.json       # S1: 文件清单
├── preproc.json        # S2: 预处理结果
├── parse.json          # S3: AST
├── analyze.json        # S4: 符号表 + COMMON 合并
├── transform.json      # S5: pass-through 转换清单
├── generate.json       # S6: 生成文件清单
├── f2c_report.json     # S7: 最终报告
├── cache/              # 增量缓存 (SHA256)
└── logs/               # 每步骤日志
```
