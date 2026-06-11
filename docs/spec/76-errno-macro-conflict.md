# `errno` 变量名与系统宏冲突修复

## 问题描述

Fortran 程序中可以合法使用 `ERRNO` 作为变量名，例如：

```fortran
PROGRAM ERRNO_
  INTEGER ERRNO
  ERRNO = -2
  print *, ERRNO
END
```

但在生成的 C++ 代码中，由于 `<errno.h>` 标准头文件定义了宏 `#define errno (*__errno_location())`，变量声明 `f2c_integer errno = {0};` 会被宏展开为 `f2c_integer (*__errno_location()) = {0};`，导致编译失败。

**触发原因**: 生成的 `.cpp` 文件通过 `#include "errno.h"`（生成的头文件名与源文件名一致）间接引入系统头文件 `<errno.h>`。即便没有显式包含，`<cerrno>` 或包含 `errno.h` 的其他头文件也可能通过 `runtime/common.h` 引入。

## 修改方案

### `deepf2c/codegen/generator.py`

在 `CXX_KEYWORDS` 集合中添加 `"errno"`，使 `_safe_ident("errno")` 返回 `"errno_"`。这沿用了已有的 C++ 保留字转义机制，无需新增代码路径。

```python
CXX_KEYWORDS: Set[str] = {
    ...
    # System macro names that conflict with Fortran variables (e.g. errno in <errno.h>)
    "errno",
}
```

## 影响

### 已修复
- `errno` — C++编译失败 → PASS

## 文件变更
- `deepf2c/codegen/generator.py` — `CXX_KEYWORDS` 添加 `"errno"`
- `PROGRESS.md` — 更新 `errno` 状态及统计表
