# 01 — 上手

> 目标：从零到"跑通一次转换 + 跑通一次回归"，并知道下一步去哪。

---

## 1. 环境要求

`README.md:35-42`：

- **Python 3.12+**，使用 `python3`（或仓库 `.venv/bin/python`）运行入口脚本。
- C++ 编译器：`g++ 8+`（编译生成的 C++）。默认 `g++`（`README.md:35`）。
- Fortran 编译器：`gfortran` 或 `ifort`（跑参考侧验证）。
- CMake 3.16+。

**Python 静态检查工具（非强制）**（`pyproject.toml`）：ruff（lint）、mypy、pytest、pytest-cov、
vulture、bandit、import-linter。仓库根有 `.venv/`。

---

## 2. 第一次转换：单文件

```bash
python3 scripts_v2/run_pipeline.py path/to/source.f
```

生成的 C++ 落在 `.f2c_output/`（可用 `--output-dir/-o` 改）。
`run_pipeline.py:1-17` 只是入口，它把仓库根插进 `sys.path` 后调用 `src.pipeline.main`。

### 管线有 7 个 step

`src/pipeline.py:23-31`：

```
discover → survey → preproc → parse → fallback → transpile → package
```

真正的 16-pass 编译器管线在 **transpile** 这一步内部（见
[`architecture/pipeline.md`](architecture/pipeline.md)）。

### 常用 step 控制

```bash
# 只解析,不生成
python3 scripts_v2/run_pipeline.py src/ --to-step parse

# 仅跑单个步骤（注意：preproc → parse → transpile 默认内存直传，跨进程 --from-step transpile 会被拒绝）
python3 scripts_v2/run_pipeline.py src/ --step parse

# 跨文件模块独立编译（生成/消费 .f2cmod）与分层并行转译
python3 scripts_v2/run_pipeline.py src/ --mod-dir build/mods

# 看状态 / 清中间产物
python3 scripts_v2/run_pipeline.py --status
python3 scripts_v2/run_pipeline.py --clean
```

### 数字宽度与语义 flag

这些 flag 直接决定生成码里 `INTEGER`/`REAL`/`SAVE` 的语义，他们的开关直接影响原 Fortran 代码的行为，
因此 Cpp 侧的生成码也会因为这些构建选项而改变。（`AGENTS.md` §7）：

| flag | 含义 | 对应 Fortran |
|---|---|---|
| `--int8` | `INTEGER` 视为 8 字节 | `-i8` |
| `--real8` | `REAL` 视为 8 字节 | `-r8` |
| `--fno-automatic` | 所有局部变量隐式 SAVE | `-fno-automatic` / `-save` |
| `--finit-local-zero` | 局部数值初值置零（默认关，与 gfortran 一致） | `-finit-local-zero` |
| `--inplace` | `.cpp/.h` 生成在 `.f` 旁边 | — |
| `--source-map` | 生成 `#line` 指令 | — |

`src/pipeline.py:268-297` 是权威定义。

### 调试管线

```bash
# 跑到指定 pass 就停
python3 scripts_v2/run_pipeline.py src/ --stop-after bound-lowering

# 只跑名字里含某子串的 pass
python3 scripts_v2/run_pipeline.py src/ --pass-filter common

# 类似 LLVM opt 的 --opt-bisect-limit
python3 scripts_v2/run_pipeline.py src/ --bisect-limit 20

# 每个 pass 写一份 JSON 快照;加 --dump-ir 写全量 HIR/CppIR 树
python3 scripts_v2/run_pipeline.py src/ --debug-pipeline --dump-ir
```

这些开关定义在 `src/pipeline.py:284-297`，实现见
`src/passes/infrastructure.py:469-472`（`stop_after`/`pass_filter`/`bisect_limit`）。

---

## 3. 第一次回归

**测试集的硬规则**（`AGENTS.md` "🛠 Script Reference"、`docs/reference/scripts.md`）：
**永远不要自己写批量转换/编译/diff 脚本**。所有测试验证都走 `scripts_v2/test.py`。

```bash
# 全量(默认: gfortran+ifort × i4+i8 四个配置)
python3 scripts_v2/test.py run

# 单文件 / 按名字过滤
python3 scripts_v2/test.py run add_reals
python3 scripts_v2/test.py run --filter common

# 只跑 4 字节 / 只跑 8 字节
python3 scripts_v2/test.py run -i 4
python3 scripts_v2/test.py run -i 8

# 只用一个编译器
python3 scripts_v2/test.py run --fc gfortran
```

> **关于 `-i`**：`-i 4` = 只跑 4-byte integer。**并行度没有开关 —— `test.py`
> 恒用全部逻辑核**（`AGENTS.md` "关于 `-i`"）。

三个子命令：`list` / `run` / `report`；不带子命令时**默认执行 `run`**。
`run` 跑全量并把结果**增量同步进 `todo_v2.yml`**（`scripts_v2/test.py:207`）；
`report` 只汇总 `tests/cache/results/` 里已存的结果，不重跑。
（`update` **不是**子命令——它已并入 `run` 的默认行为。）

```bash
python3 scripts_v2/test.py list       # 列出发现的测试
python3 scripts_v2/test.py report     # 汇总 tests/cache/results/ 的已存结果
```

测试系统的完整机制（CMake 三 target、Fortran 缓存、diff、unit 测试、perf 套件）
见 [`testing.md`](testing.md)。

---

## 4. 第一次跑验收门禁（重）

这是三语料各跑一次 all-C++ 构建 + 基准，**很重**（LAPACK 要几分钟）。

```bash
# 单语料(推荐,先跑 LAPACK 这个最快的)
python3 scripts_v2/edd_loop.py allcpp --mode release -c f2c_lapack.json

# 或依次运行各语料（顺序执行，绝不并发）
for cfg in configs/f2c_*.json; do
  python3 scripts_v2/edd_loop.py allcpp --mode release -c "$cfg"
done
```

exit 0 = 该语料 PASS。语义见 [`edd.md`](edd.md)。

---

## 5. 目录：东西都在哪

```
src/          编译器内核         → architecture/README.md, architecture/pipeline.md
scripts_v2/   EDD 引擎 + 工具     → reference/scripts.md
tests/        TDD 的 case 集      → testing.md
ALCorpora/    PDD 层(子模块)      → protocol.md
f2c_*.json    语料部署 config     → edd.md
config.json   流程 prompt 模板    → reference/scripts.md
todo_v2.yml   失败的 case 表      → tdd.md
```

---

## 6. 下一步

| 我想…… | 去 |
|---|---|
| 读懂一次转换内部发生了什么 | [`architecture/pipeline.md`](architecture/pipeline.md) |
| 加一个 pass | [`contributing.md`](contributing.md) |
| 从一个真实 error 造最小复现 | [`tdd.md`](tdd.md) |
| 量性能、判有没有回归 | [`performance.md`](performance.md) |
| 查某个脚本怎么用 | [`reference/scripts.md`](reference/scripts.md) |
