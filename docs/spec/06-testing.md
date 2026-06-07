# DeepF2C — 验证与测试

## 0. 测试案例要求

> **强制规则**：`test/` 下每个 `.f`/`.f90` 文件必须包含 `PRINT` 或 `WRITE` 语句来产生输出。
> 只有产生输出的测试才能通过 `run.py` 的 Fortran↔C++ 输出对比来验证转换正确性。
> 输出应展示该测试覆盖的语法特性/功能。

## 1. 测试框架概述

测试框架 `run.py` 对 `test/` 下每个测试案例执行四步验证：

```
Fortran 源文件 (.f)
    │
    ├─→ gfortran 编译 → 运行 → 捕获 stdout
    │
    ├─→ deepf2c 管线转换 → C++ 代码
    │
    ├─→ g++ 编译 C++ → 运行 → 捕获 stdout
    │
    └─→ 对比两个 stdout → 一致则 ✅ PASS
```

### CMake 构建方式

每个测试案例生成两个 CMake target：

- `f2c_<name>_fortran`：gfortran 编译原始 Fortran
- `f2c_<name>_cpp`：g++ 编译转换后的 C++

## 2. 测试案例组织

### 单文件测试

```
test/
├── add_reals.f          → f2c_add_reals_fortran / f2c_add_reals_cpp
├── if_arithmetic.f      → f2c_if_arithmetic_fortran / f2c_if_arithmetic_cpp
└── ...
```

### 多文件测试（目录方式）

```
test/
└── multi_common/        → f2c_multi_common_fortran / f2c_multi_common_cpp
    ├── main.f           ← 所有 .f 一起编译
    ├── set.f
    └── show.f
```

多文件测试中：
- **Fortran 版本**：`gfortran test/multi_common/*.f -o f2c_multi_common_fortran`
- **C++ 版本**：先将每个 `.f` 通过 pipeline 转为 `.cpp`，再 `g++ *.cpp -o f2c_multi_common_cpp`

## 3. 使用方式

```bash
python run.py                          # 全部 365+ 测试
python run.py add_reals stop_bare      # 指定测试（按名称）
python run.py -v                       # 显示 Fortran/C++ 输出对比
python run.py -j4                      # 4 个并行编译任务
python run.py --filter "common"        # 按名称过滤
python run.py --clean                  # 清理后运行
python run.py --keep                   # 保留构建产物
```

### 输出示例

```
Phase 1: Converting Fortran → C++ (1 tests)
  ✓ multi_common [multi]
  Done: 1/1

Phase 2: Building with CMake ...
  Build: OK

Phase 3: Running & comparing ...
  PASS add_reals
    ─────────────────────────────────────────────────────────────────
    Fortran                        │ C++
    ─────────────────────────────────────────────────────────────────
    16.0                           │ 16.0
    ─────────────────────────────────────────────────────────────────

=======================================================
  Results  (2.5s)
=======================================================
  Total:   2
  PASS:    2
  DIFF:    0
  FAIL:    0
=======================================================
```

## 4. 测试策略

| 测试类型 | 方法 | 说明 |
|---------|------|------|
| 逐语法测试 | `test/` 下每个 `.f` 对应一种 Fortran 语法结构 | 365+ 个最小案例 |
| 输出对比测试 | Fortran vs C++ stdout 完全一致 | `run.py` 自动执行 |
| 多文件测试 | 目录方式组织多个 `.f` | 验证跨文件 COMMON、函数调用 |
| ABI 兼容性测试 | 混编 Fortran + C++ 并链接运行 | 后续阶段 |
| 回归测试 | CI 中全量运行 | `run.py` 退出码反映结果 |

## 5. CI/CD 集成

```bash
# CI 中运行全部测试
python run.py && echo "ALL TESTS PASSED" || echo "SOME TESTS FAILED"

# 分步运行（CI 流水线）
python pipeline.py test/add_reals.f --to-step parse
python pipeline.py --from-step analyze --to-step generate
```

## 6. 测试案例规模

| 类别 | 文件数 | 说明 |
|------|--------|------|
| 单文件 .f (F77) | ~320 | 覆盖 F77 全部语法 |
| 单文件 .f90 (F90) | ~42 | 覆盖 F90 扩展语法 |
| 多文件目录 | ~1 | 跨文件 COMMON 等场景 |
| **总计** | **~365** | |
