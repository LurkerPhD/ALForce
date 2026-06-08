# DeepF2C — 验证与测试

## 0. 测试案例要求

> **强制规则**：`test/` 下每个 `.f`/`.f90` 文件必须包含 `PRINT` 或 `WRITE` 语句来产生输出。
> 只有产生输出的测试才能通过 `run.py` 的 Fortran↔C++ 输出对比来验证转换正确性。

## 1. 测试框架概述

测试框架 `run.py` 采用 **5 阶段混合 Python/CMake** 架构：

```
Fortran 源文件 (.f)
    │
Phase 1 ─ CMake configure  ─── 配置构建目录
Phase 2 ─ Build Fortran     ─── gfortran 编译原始 Fortran（逐个 cmake --build）
Phase 3 ─ Convert           ─── run.py 直接调用 run_pipeline.py（7 步管线）
Phase 4 ─ Build C++         ─── g++ 编译转换后的 C++（逐个 cmake --build）
Phase 5 ─ Run & Compare     ─── 运行可执行文件 → 对比 stdout → PASS/DIFF/SKIP
```

### 设计决策

| 决策 | 说明 |
|------|------|
| **Convert 由 run.py 管理** | 不再作为 cmake target，便于显示进度和并行控制 |
| **Fortran 先构建** | 只有 Fortran 编译成功的案例才执行转换，避免浪费 |
| **Skip 传播** | 每 phase 的失败/跳过通过 `skip_reasons` 字典累积传递 |
| **逐个构建** | Phase 2/4 逐个 `cmake --build -jN`，保证每个 target 输出清晰 |
| **并行转换** | Phase 3 支持 `ThreadPoolExecutor` 并行执行管线 |

### CMake 构建方式

每个测试案例在 `test/CMakeLists.txt` 中生成两个 CMake target：

- `f2c_<name>_fortran`：gfortran 编译原始 Fortran
- `f2c_<name>_cpp`：g++ 编译转换后的 C++（不再依赖 convert target）

## 2. 黑名单机制

`run_blacklist.json` 按类别管理已知问题：

| 类别 | 含义 | Phase 1 后 |
|------|------|-----------|
| `gfortran` | gfortran 不兼容 | 合并到 `convert` 黑名单 |
| `convert` | 无法转换（语法不支持等） | 跳过所有 phase |
| `build` | 可转换但 C++ 编译失败 | Fortran 仍构建，不转换 |
| `diff` | 编译通过但输出差异 | 正常构建，Phase 5 标为 SKIP |

黑名单条目通过 `skip_reasons: dict[str, str]` 在 5 个 phase 之间累积传递，每个 phase 统一在顶部列出所有 SKIP 项（含原因）。

## 3. 使用方式

```bash
python run.py                          # 全部测试
python run.py add_reals array_ops      # 指定测试
python run.py -j4                      # 并行编译（4 线程）
python run.py --filter "common"        # 按名称过滤
python run.py --run fort               # 只打印 Fortran 输出
python run.py --run cpp                # 只打印 C++ 输出
python run.py --int8 --real8           # 匹配 Fortran -i8 -r8
python run.py --gfortran               # gfortran 后缀模式
python run.py --clean                  # 清理后运行
```

## 4. Phase 输出格式（统一）

所有 phase 遵循相同格式：

1. **Phase 标题** — 含实际操作案例数
2. **SKIP 行** — 所有应跳过的案例（含原始原因），集中列在顶部
3. **逐项结果** — `[i/n]` 标号 + 目标名 + 状态（✓/FAIL/PASS/DIFF）
4. **小结行** — 成功数 / 失败数 / 跳过数 + `(total: N)`，总和始终等于总案例数

彩色输出：🟢 成功 / 🔴 失败 / 🟡 跳过 / 🔵 目标名。子进程输出仅写日志不刷屏。

### Phase 2 — Build Fortran

```
Phase 2: Build Fortran executables (30 tests)
  SKIP test_a (convert blacklist)
  SKIP test_b (build blacklist)
    [ 1/30] f2c_xxx_fortran ... ✓
    [ 2/30] f2c_yyy_fortran ... FAIL
    ...
  28 built, 2 failed, 5 skipped  (total: 35)
```

### Phase 3 — Convert（run.py 直接管理）

只转换 Fortran 构建成功的案例。Phase 2 失败案例以 `fortran build failed` 原因加入 skip。

- **顺序模式**（`-j1`）：`Popen` + 行缓冲流式输出（仅写日志）
- **并行模式**（`-jN`）：`ThreadPoolExecutor` 并发，完成时逐个打印结果

```
Phase 3: Convert Fortran → C++ (28 tests)
  SKIP test_a (convert blacklist)
  SKIP yyy (fortran build failed)
    [ 1/28] xxx ... ✓
    ...
  26 converted, 2 failed, 7 skipped  (total: 35)
```

### Phase 4 — Build C++

只构建转换成功的案例。转换失败以 `convert failed` 原因加入 skip。

### Phase 5 — Run & Compare

只对 Fortran 和 C++ 可执行文件都存在（且不在 diff 黑名单）的案例做对比。缺失可执行文件或 diff 黑名单的案例作为 SKIP 显示。

```
Phase 5: Run & compare (25 tests)
  SKIP test_a (convert blacklist)
  SKIP yyy (fortran build failed)
  SKIP zzz (diff blacklist)
  SKIP www (cpp exe missing)
    [ 1/35] PASS xxx
    [ 2/35] DIFF yyy
    ...
  24 pass, 1 diff, 10 skipped  (total: 35)
```

## 5. 日志

测试日志写入 `build_test/test_run.log`，每行带 `[HH:MM:SS]` 时间戳。所有子进程输出（管线 step、编译器输出）只写日志不刷屏幕。

## 6. 测试构建目录

```
build_test/
├── test_run.log           # 完整运行日志（带时间戳）
├── fort_exe/              # Fortran 可执行文件
├── cpp_exe/               # C++ 可执行文件
├── gen/<name>/            # 每个案例的转换产物（.cpp/.h）
├── work/<name>/           # 管线中间文件
└── CMakeFiles/ Makefile   # cmake 内部
```

## 7. 对比方式

严格逐行 `rstrip` 字符串比较，不做浮点容差。不一致时日志输出并排对比。

## 8. CI 集成

```bash
python run.py -j4 && echo "ALL TESTS PASSED" || echo "SOME TESTS FAILED"
```

## 9. 测试案例规模

| 类别 | 文件数 | 说明 |
|------|--------|------|
| 单文件 .f (F77) | ~320 | 覆盖 F77 全部语法 |
| 单文件 .f90 (F90) | ~42 | 覆盖 F90 扩展语法 |
| 多文件目录 | ~3 | 跨文件 COMMON 等场景 |
| **总计** | **~365** | |
