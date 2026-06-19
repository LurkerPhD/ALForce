# 41: Project manifest scanning API (0.1 接口设计)

## 问题描述

多文件项目中，每次都需要列出所有 `.f` 文件作为管道输入。需要一种方式：
1. 自动扫描项目目录，递归发现所有 Fortran 源文件
2. 支持已有的 `manifest.json` 作为输入（手工指定文件列表）
3. 命令行支持 `--project /path` 方式调用

## 接口设计

### 方式 A：扫描目录，生成 manifest.json

```python
def scan_project(root: Path) -> dict:
    """Recursively scan a directory for Fortran source files.
    
    Returns a manifest dict with keys:
    - "f": list of relative paths to .f / .for / .f77 files
    - "f90": list of relative paths to .f90 / .f95 / .f03 / .f08 files
    """
    ...
```

### 方式 B：接受 root + 已有的 manifest.json

```bash
run_pipeline.py --project /path/to/proj                    # 自动扫描
run_pipeline.py --project /path/to/proj --manifest m.json  # 使用已有清单
```

### manifest.json 格式

```json
{
  "f": ["src/main.f", "lib/sub.f"],
  "f90": ["mod/types.f90"]
}
```

### manifest.json vs 现有 API 的关系

| 概念 | 说明 |
|------|------|
| `--project` 标志 | 新入口，输入项目根目录 |
| `--manifest` 标志 | 可选，与 `--project` 配合使用 |
| 现有 `--paths` | 保持向后兼容，直接传文件/目录列表 |
| 现有 JSON config | 保持向后兼容，`{"f": [...]}` 格式 |

manifest.json 管道将从文件中读取源文件列表，而不是从命令行参数解析。`step1_discover.py` 内部通过 `collect_fortran_files()` 已支持目录递归扫描（`os.walk`），因此 manifest 模式只需在入口处将 manifest 内容转为 paths 即可。

## 后续

- 0.2 manifest.json 格式详细规范
- 0.3 manifest + f2c_convert.txt 的关联
- 0.4 CLI 入口实现
