# ALForce 内核设计文档 — S1–S7 管线步骤 / 调度器 / 步骤间产物

> 读者假定：**完全不了解本项目**。
> 纪律：本文所有事实来自**代码本身**（函数体、分支、常量表、字面量表、`argparse` 定义）。
> docstring / 注释仅用于定位，不作为事实依据；凡只能靠注释支撑的结论标注「注释云云，代码未证实」；
> 代码与注释矛盾时以代码为准并显式标注。每条论断附 `相对路径:行号`。
> 无法从代码确定处写 `待确认`。

本文覆盖的文件：

| 文件 | 行数 | 角色 |
|---|---|---|
| `src/pipeline.py` | 470 | 管线调度器 + CLI 入口逻辑 |
| `src/pipeline_utils.py` | 285 | 步骤共享工具：JSON I/O、step marker、manifest、异常层级 |
| `src/steps/step1_discover.py` | 120 | S1 发现源文件 |
| `src/steps/step_survey.py` | 455 | S2 结构化普查 |
| `src/steps/step2_preproc.py` | 856 | S3 预处理 |
| `src/steps/step3_parse.py` | 225 | S4 词法/语法分析 |
| `src/steps/step_fallback.py` | 243 | S5 不可解析文件的回退头 |
| `src/steps/step6_transpile.py` | 383 | S6 转译（跑 42-pass 流水线） |
| `src/steps/step7_package.py` | 50 | S7 打包/报告 |
| `src/compile_commands.py` | 218 | `compile_commands.json` / protocol 的权威解析 |
| `src/output_layout.py` | 180 | 输出目录布局唯一规则 |
| `scripts_v2/run_pipeline.py` | 21 | 命令行入口 |
| `ALCorpora/alcorpora/tree_anchor.py` | 127 | `${TREE}` 占位符与展开（被 `compile_commands.py` 导入） |

---

## 0. 全局图景

### 0.1 两套"步骤"概念必须区分

项目里有**两种**流水线，本文只讲**第一种**（S1–S7 步骤级）：

1. **步骤级管线**（`src/steps/*.py`）：把"一个 Fortran 项目"变成"一批 .cpp/.h"的 7 个可断点续跑阶段。由 `src/pipeline.py` 调度。
2. **Pass 级管线**（`src/passes/*.py`）：S6 内部跑的 42 个 IR pass，`dict AST → HIR → CppIR → C++ 文本`。由 `src/passes/pipeline_def.py:64` 的 `create_full_pipeline()` 构造。

`AGENTS.md` 说的 "42 Passes" 指第二种；`step6_transpile.py:2` 的顶注写 "full 40-pass pipeline"（注释云云，与 `pipeline_def.py:65` 的 docstring "canonical 42-pass" 互相矛盾；代码事实是 `create_full_pipeline()` 里 `len(_PIPELINE_PASSES) == 42`）。

### 0.2 调度模型：in-process vs subprocess

`src/pipeline.py:23-31` 定义 7 步的 `(name, module)` 列表：

```python
STEPS = [
    ("discover",   "src.steps.step1_discover"),
    ("survey",     "src.steps.step_survey"),
    ("preproc",    "src.steps.step2_preproc"),
    ("parse",      "src.steps.step3_parse"),
    ("fallback",   "src.steps.step_fallback"),
    ("transpile",  "src.steps.step6_transpile"),
    ("package",    "src.steps.step7_package"),
]
```

`STEP_INDEX`（`pipeline.py:33`）是 name→序号 的字典，CLI 的 `--from-step/--to-step/--step` 靠它定位。

**只有 `parse` 与 `transpile` 在当前进程内执行**（`_IN_PROCESS_STEPS`，`pipeline.py:51-54`）；其余 5 步走子进程。选择在 `run_step`（`pipeline.py:93-94`）：`_import_step_function` 返回非 None 即 in-process。

| 步骤 | 执行方式 | in-process 入口函数 |
|---|---|---|
| discover | subprocess | — |
| survey | subprocess | — |
| preproc | subprocess | — |
| **parse** | **in-process** | `src.steps.step3_parse:run_parse` |
| fallback | subprocess | — |
| **transpile** | **in-process** | `src.steps.step6_transpile:run_transpile` |
| package | subprocess | — |

**为什么 parse/transpile 走进程内**：`_IN_PROCESS_RESULTS`（`pipeline.py:61`）把 parse 的结果直接交给同进程的 transpile，避免在磁盘上往返几百 MB 的 `parse.json`。代码事实：`parse.json` **仍然照写**（`step3_parse.py:208`），进程内交接只是跳过回读（`pipeline.py:113-114` 注释云云，与 `run_step` 代码一致）。

> **注意**：`_IN_PROCESS_RESULTS` 以 `work_dir` 为键（`pipeline.py:114,117`）。进程内交接仅在 **parse 与 transpile 在同一进程、同一 work_dir** 时成立；单独跑 `--step parse` 后再 `--step transpile`（两个进程）时字典是空的，`run_transpile` 回落到 `read_json(parse.json)`（`step6_transpile.py:281-282`）。

### 0.3 工作目录布局

| 路径 | 来源 | 说明 |
|---|---|---|
| `--output-dir` / `-o` | `pipeline.py:257` | 默认 `.f2c_output`，生成的 `.cpp`/`.h` 落此 |
| `--work-dir` / `-w` | `pipeline.py:256` | 默认 `None`；未显式给时在 `main()` 里置为 `<output-dir>/.f2c_work`（`pipeline.py:441-442`） |

即默认 `<output-dir>/.f2c_work/` 存所有中间产物，`<output-dir>/` 存最终 C++ 与 `runtime/` 软链。

---

## 1. `src/pipeline.py` — 调度器（逐职责）

### 1.1 `run_step(step_name, script, work_dir, ...)` — `pipeline.py:75-143`

签名参数（全部，含默认）：

| 参数 | 默认 | 用途 |
|---|---|---|
| `step_name` | — | `STEPS` 里的名字 |
| `script` | — | 模块名（如 `src.steps.step1_discover`）；**实际被子进程路径覆盖**，见 1.2 |
| `work_dir` | — | 中间产物目录 |
| `paths` | `None` | 仅 discover 用（`pipeline.py:163`） |
| `config_path` | `None` | 透传 `--config` |
| `output_dir` | `".f2c_output"` | 透传 |
| `force` | `False` | 透传 `--force` |
| `int8` / `real8` | `False` | 透传 |
| `fno_automatic` | `False` | 透传 |
| `finit_local_zero` | `False` | 透传 |
| `fc` | `"gfortran"` | 透传 |
| `include_dirs` | `None` | 仅 preproc 用 |
| `compile_commands` | `None` | 仅 discover 用 |
| `tree_roots` | `None` | transpile 用 |
| `quiet` | `False` | 抑制 stdout |
| `inplace` | `False` | transpile 用 |
| `stop_after` / `pass_filter` / `bisect_limit` | `None` | transpile 用（pass 级控制） |
| `debug_pipeline` | `False` | transpile 用 |
| `source_map` / `dump_ir` | `False` | transpile 用 |

**in-process 分支**（`pipeline.py:93-120`）：
- 先 `_import_step_function(step_name)`（`pipeline.py:64-72`）用 `importlib.import_module` 取 `run_*` 函数。
- 构造 `kwargs = {"work_dir": work_dir}`（`pipeline.py:97`）。
- 若 `step_name == "transpile"`，逐个塞入 `output_dir/int8/real8/fno_automatic/finit_local_zero/fc/inplace/stop_after/pass_filter/bisect_limit/debug_pipeline/source_map/dump_ir/tree_roots`，并 `kwargs["parse_result"] = _IN_PROCESS_RESULTS.pop(work_dir, None)`（`pipeline.py:98-114`）。
- 调 `result = step_fn(**kwargs)`（`pipeline.py:115`）。
- 若 `step_name == "parse"`，写回 `_IN_PROCESS_RESULTS[work_dir] = result`（`pipeline.py:116-117`）。

**关键事实：in-process 分支不用 `force`**。`run_parse` 签名里虽有 `force`，但 `run_step` 未传（`pipeline.py:97` 只给 `work_dir`），故 in-process 的 parse 让 `force` 走默认 `False`；`run_parse` 内部也不读 `force`（`step3_parse.py:165,175-208` 全文不引用）。`run_transpile` 索性没有 `force` 形参（`step6_transpile.py:265-275`）。`--force` 实际只作用于 `_run_pipeline_steps` 里 `check_step_done(...) and not args.force` 这句跳过判断（`pipeline.py:382`）。

**subprocess 分支**（`pipeline.py:122-143`）：
- `cmd = _build_step_cmd(...)`（见 1.2）。
- `env["PYTHONPATH"]` 前置 project root（`pipeline.py:132-135`），保证子进程能 `import src.*`。
- `subprocess.run(cmd, cwd=os.getcwd(), ...)`（`pipeline.py:136`）；`quiet` 时 `stdout=stderr=DEVNULL`。
- 返回码非 0 → `raise StepError(..., step=step_name, code=returncode)`（`pipeline.py:137-140`）。
- 返回 `None`（子进程无 in-memory 结果）。

### 1.2 `_build_step_cmd(...)` — `pipeline.py:146-196`（子进程命令构造）

`script_path = _STEP_SCRIPTS.get(step_name, script)`（`pipeline.py:161`）。`_STEP_SCRIPTS`（`pipeline.py:37-45`）为**全部 7 步**都给了绝对 `.py` 路径，因此 `STEPS` 里第二列的模块名在本函数里**永远被覆盖**，仅作元数据（`script` 参数只在 `_STEP_SCRIPTS` 缺项时才生效，而它不缺项）。

命令行固定前缀 `[sys.executable, script_path, "--work-dir", work_dir]`（`pipeline.py:162`）。随后按步骤追加：

| 步骤 | 追加的 flag | 代码 |
|---|---|---|
| discover | `--paths <p...>`（仅当 `paths` 非空）；`--compile-commands <f>`（若有） | `pipeline.py:163-164,167-168` |
| preproc | 每个 include_dir 一个 `--include-dir <d>`；`--fc <fc>` | `pipeline.py:169-172` |
| transpile | `--output-dir`；`--fc`；每个 tree_root 一个 `--tree-root`；条件追加 `--int8`/`--real8`/`--fno-automatic`/`--finit-local-zero`/`--inplace`/`--source-map` | `pipeline.py:173-191` |
| fallback / package | `--output-dir` | `pipeline.py:192-193` |
| 所有步骤 | 若有 config_path：`--config <f>` | `pipeline.py:165-166` |
| 所有步骤 | 若 `force`：`--force` | `pipeline.py:194-195` |

**重要事实**：`_build_step_cmd` **不追加** `--stop-after` / `--pass-filter` / `--bisect-limit` / `--debug-pipeline` / `--dump-ir`。这些 flag 只在 in-process 路径经 `run_step` 传给 `run_transpile`。由于 transpile 恒为 in-process（1.1），`_build_step_cmd` 的 `step_name == "transpile"` 分支（`pipeline.py:173-191`）在正常调度下**不可达**（除非有人把 `_IN_PROCESS_STEPS` 里的 transpile 移除，待确认是否有此意图）。

### 1.3 CLI 参数（`_build_arg_parser`，`pipeline.py:230-300`）逐项

| Flag | 别名 | 类型/默认 | 语义（代码事实） |
|---|---|---|---|
| `paths` | positional | `nargs="*"` | 文件/目录/glob/JSON 路径 |
| `--config` | `-c` | `None` | JSON 配置文件；只有 discover 真正读它 |
| `--project` | | `None` | 递归扫描目录成 manifest |
| `--manifest` | | `None` | 输入 manifest JSON（与 `--project` 配合或独立） |
| `--single` | | `None` | 单文件；其父目录作项目根 |
| `--work-dir` | `-w` | `None` | 中间产物目录 |
| `--output-dir` | `-o` | `.f2c_output` | C++ 输出目录 |
| `--from-step` | | `None`，choices=step names | 起始步 |
| `--to-step` | | `None`，choices=step names | 结束步 |
| `--step` | | `None`，choices=step names | 只跑单步（且禁用 skip，`pipeline.py:382`） |
| `--force` | `-f` | `store_true` | 重跑所有步骤 |
| `--dry-run` | | `store_true` | 只打印计划 |
| `--status` | | `store_true` | 显示状态 |
| `--clean` | | `store_true` | 清理中间产物 |
| `--int8` | | `store_true` | INTEGER 按 8 字节 |
| `--real8` | | `store_true` | REAL 按 8 字节 |
| `--fc` | | `"gfortran"` | Fortran 编译器名 |
| `--fno-automatic` | | `store_true` | 局部变量隐式 SAVE |
| `--finit-local-zero` | | `store_true` | 局部 INTEGER/REAL/COMPLEX 置零 |
| `--inplace` | | `store_true` | `.cpp/.h` 生成在 `.f` 旁 |
| `--include-dir` | | `append`，默认 `[]` | INCLUDE 搜索目录，可重复 |
| `--compile-commands` | | `None` | 每文件编译 flag 的 `compile_commands.json` |
| `--tree-root` | | `append`，默认 `[]` | 源码树根，可重复 |
| `--stop-after` | | `None` | transile pass 级：跑到该 pass 名为止 |
| `--pass-filter` | | `None` | pass 级：只跑名字含该子串的 pass |
| `--bisect-limit` | | `int`，`None` | pass 级：跑够 N 个 pass 即停 |
| `--debug-pipeline` | | `store_true` | 写每 pass JSON 快照到 `<output-dir>/pass_dumps/` |
| `--dump-ir` | | `store_true` | 配合 `--debug-pipeline`，快照含完整 HIR/CppIR 树 |
| `--source-map` | | `store_true` | 生成的 C++ 里发 `#line` 指令 |
| `--quiet` | `-q` | `store_true` | 抑制一切 stdout |

### 1.4 `main()` 控制流（`pipeline.py:413-462`）

1. `args = parser.parse_args()`（`:415`）。
2. `--clean` → `cmd_clean(args.work_dir, ...)` 后 `return`（`:418-420`）。
3. `--status` → `cmd_status(args.work_dir, ...)` 后 `return`（`:422-424`）。
4. `paths, config = _resolve_input_paths(args)`（`:426`）。
5. 若既无 paths 又无 `--from-step` → `raise ConfigError`（`:428-429`）。
6. 计算步区间（`:431-438`）：`--step` 时 `start=end=STEP_INDEX[step]`；否则 `start=STEP_INDEX.get(from_step, 0)`、`end=STEP_INDEX.get(to_step, len(STEPS)-1)`。
7. work_dir 缺省补 `.f2c_output/.f2c_work`（`:440-442`），`os.makedirs`（`:445`）。
8. 打印计划（非 quiet，`:447-454`）。
9. `--dry-run` → 打印后 `return`（`:456-459`）。**注意**：`dry-run` 在 `makedirs` 之后才判（`:445` 先于 `:456`），所以 dry-run 仍会创建 work 目录。
10. `_run_pipeline_steps(args, paths, start_idx, end_idx)`（`:462`）。

顶层异常：`__main__` 块捕获 `PipelineError`，打印 `[ERROR]` 并 `sys.exit(e.code)`（`:465-470`）。

### 1.5 `_run_pipeline_steps` 与 checkpoint/resume（`pipeline.py:374-411`）

```python
for i in range(start_idx, end_idx + 1):
    step_name, script = STEPS[i]
    if check_step_done(step_name, args.work_dir) and not args.force and not args.step:
        print(f"[SKIP] {step_name} ...")
        continue
    run_step(...)
```

**checkpoint 机制就是"产物文件是否存在"**：`check_step_done`（`pipeline_utils.py:121-126`）查 `<work_dir>/<step 的输出文件名>` 是否 `exists()`。resume 由此自动成立——重跑时已完成的步骤打印 `[SKIP]` 跳过（`pipeline.py:382-385`）。`--force` 与 `--step` 都绕过 skip。

**`--status`（`cmd_status`，`pipeline.py:199-212`）**：打印 work_dir、`get_completed_steps`、`get_next_step`。

**`--clean`（`cmd_clean`，`pipeline.py:215-227`）**：`shutil.rmtree(work_dir)`，再 `rmtree(".f2c_output")`（**硬编码字面量**，非 `args.output_dir`）。

> **代码事实（疑似缺陷）**：`--clean` / `--status` 在 `main()` 里于 work_dir 缺省赋值（`:441`）**之前**调用（`:418`/`:422`）。若用户不给 `-w`，`args.work_dir` 为 `None`，则 `cmd_clean` 的 `Path(None)`（`:218`）与 `cmd_status`→`get_completed_steps(None)`→`check_step_done` 的 `Path(None)/file`（`pipeline_utils.py:126`）都会抛 `TypeError`。故 `--clean`/`--status` 实际要求显式 `-w`，或本身就是待修的 bug。**待确认**作者意图。

### 1.6 输入路径解析 `_resolve_input_paths`（`pipeline.py:321-372`）

按下列顺序填 `paths`（后者在前者为空时才生效）：

1. positional `args.paths`。
2. `--project`：有 `--manifest` → `load_manifest(manifest, root=project)`；否则 `scan_project(project)` 后拼绝对路径（`:331-339`）。产物空 → `ConfigError`（`:338-339`）。
3. `--manifest`（无 `--project`）→ `load_manifest(manifest)`，相对 manifest 父目录解析（`:341-343`）。
4. `--single`（且前面为空）→ 校验 `isfile`，取绝对路径（`:346-350`）。
5. `--compile-commands`（且前面为空）→ `parse_compile_commands(Path(args.compile_commands))`，取 `str(c.file)`（`:352-355`）。
6. `--config`（且前面为空）→ `load_config`，若 `is_manifest` 则按 config 父目录解析 `f/f90`，否则若含 `f` 取 `config["f"]`（`:357-367`）。
7. 若仍为空且唯一 positional 是 `.json` → `_load_json_config_paths`（`:369-371`）。

> **注意**：第 5 步调用 `parse_compile_commands` **未传 `tree_root`**（`:354`）。若该文件是含 `${TREE}` 的 protocol，`_tree_expand` 会 `raise ValueError`（`compile_commands.py:87-92`）。即此路径只适用于路径为绝对/相对的真实 compile database，不适用于 protocol。

### 1.7 manifest 概念（两义，务必区分）

| 概念 | 产生者 | 消费者 | 结构 |
|---|---|---|---|
| **输入 manifest** | `scan_project`（`pipeline_utils.py:186`）/ 用户文件 | `--manifest`、`--project`、`_load_json_config_paths` | 仅 `{"f": [...], "f90": [...]}` 两组相对路径 |
| **产物 manifest.json** | S1 discover（`step1_discover.py:72-116`） | S2 survey、S3 preproc、S6 transpile | `{step, version, config, files:[{id,path,abs_path,format,size_bytes,sha256,flags?}], total_count, skipped}` |

`is_manifest`（`pipeline_utils.py:144-147`）判定"输入 manifest"：`set(keys) <= {"f","f90"}` 且含 `f` 或 `f90`。**S1 产出的 manifest.json 不满足此判定**（它有 `step/version/...` 等键），所以二者不可互换——`load_manifest` 读 `f/f90`，读不了 S1 的 `files` 列表（`pipeline_utils.py:220-221`）。

---

## 2. `src/pipeline_utils.py` — 逐函数

### 2.1 异常层级（`pipeline_utils.py:30-52`）

| 类 | 基类 | 字段 |
|---|---|---|
| `PipelineError` | `Exception` | `message: str`, `step: str = ""`, `code: int = 1`（`:38-42`） |
| `StepError` | `PipelineError` | 无新增（`:45-47`） |
| `ConfigError` | `PipelineError` | 无新增（`:50-52`） |

调度器顶层只捕获 `PipelineError`（`pipeline.py:468`）并 `sys.exit(e.code)`。

### 2.2 JSON I/O（`pipeline_utils.py:57-80`）

| 函数 | 签名 | 语义 |
|---|---|---|
| `read_json` | `(work_dir: str, filename: str) -> dict` | 读 `<work_dir>/<filename>`；不存在 → `PipelineError(step="read_json")`（`:63`） |
| `write_json` | `(work_dir, filename, data) -> None` | 紧凑写（`json.dumps` 无 `indent`），`ensure_ascii=False`；自动 `mkdir(parents=True)`（`:76-79`）。原因注释云云：checkpoint 可达数百 MB，pretty-print 约翻倍（`:70-73`） |

### 2.3 其他工具

| 函数 | 行 | 语义 |
|---|---|---|
| `file_sha256(filepath)` | `:84-90` | 8 KiB 分块 SHA256 |
| `setup_logging(work_dir, step_name)` | `:95-101` | `logging.basicConfig(level=WARNING, stream=stderr)`；`work_dir`/`step_name` 参数**未使用** |
| `try_int(s)` | `:270-285` | 纯整数字面量解析；`bool` 被拒；符号串返回 `None` |

### 2.4 step marker / 完成判定（`pipeline_utils.py:106-139`）

```python
STEP_OUTPUT_FILES = {
    "discover":   "manifest.json",
    "survey":     "survey.json",
    "preproc":    "preproc.json",
    "parse":      "parse.json",
    "fallback":   "fallback.json",
    "transpile":  "generate.json",   # 注释云云：曾用 'transpile.json'，致 skip/--status 失效
    "package":    "f2c_report.json",
}
STEP_ORDER = ["discover","survey","preproc","parse","fallback","transpile","package"]
```

| 函数 | 行 | 语义 |
|---|---|---|
| `check_step_done(step_name, work_dir)` | `:121-126` | `<work_dir>/<STEP_OUTPUT_FILES[step]>` 是否存在；未知步骤名返回 `False` |
| `get_completed_steps(work_dir)` | `:129-131` | 按 `STEP_ORDER` 过滤出已完成的步骤名列表 |
| `get_next_step(work_dir)` | `:134-139` | 第一个未完成步骤名，全完成返回 `None` |

> **注意**：transpile 的 marker 是 `generate.json`（S6 写，`step6_transpile.py:349`），而 step 名与文件名不一致，是历史遗留（`pipeline_utils.py:112-113` 注释云云）。

### 2.5 配置与发现辅助

| 函数 | 行 | 语义 |
|---|---|---|
| `is_manifest(config)` | `:144-147` | 见 1.7 |
| `load_config(config_path)` | `:150-166` | `None`→`{}`；不存在→stderr 警告并 `{}`；`.yaml/.yml` 用 PyYAML（缺失则回退 JSON）；否则 JSON |
| `is_fortran_file(f)` | `:176-178` | 后缀 ∈ `FORTRAN_EXTENSIONS`（`:171`，含大小写变体 `.F/.FOR/...`） |
| `is_free_format(f)` | `:181-183` | 后缀 ∈ `FREE_FORMAT_EXTENSIONS`（`:173`，仅 `.f90/.f95/.f03/.f08` 及其大写） |
| `scan_project(root)` | `:186-210` | `os.walk` + 按 `is_fortran_file` 过滤；`.f90/.f95/.f03/.f08`（**小写判定**，`:206`）入 `f90`，其余入 `f`；返回 `{"f":[...],"f90":[...]}` 相对路径；根不存在 → `ConfigError` |
| `load_manifest(path, root="")` | `:213-227` | 读 `f/f90`；`root` 缺省用 manifest 父目录；文件不存在→stderr 警告并跳过 |
| `collect_fortran_files(paths)` | `:230-264` | 对每个路径：目录→递归、文件→校验后缀、含 `*?[`→`glob(recursive=True)`、否则按文件路径处理；按 `abspath` 去重后 `sorted` 返回 |

---

## 3. S1 — DISCOVER（`src/steps/step1_discover.py`）

### 3.1 输入（`main`，`step1_discover.py:20-43`）

- CLI：`--work-dir`、`--paths`（`nargs="*"`）、`--config`、`--compile-commands`、`--force`（`:22-27`）。`--force` 定义了但 `main` 从不使用。
- 路径来源 `_resolve_input_paths`（`:55-60`）：`args.paths` → 否则 `config["paths_input"]` → 否则 `config["f"]`。
- 配置来源 `_load_config`（`:46-52`）：只读 `args.config` 指向的 JSON（**不接受 YAML**，直接 `json.load`）。

> **代码事实**：调度器在 `_run_pipeline_steps` 已解析好 `paths` 并以 `--paths` 传入（`pipeline.py:163`），所以 discover 的 config 路径回退分支在正常调度下不被触发。

### 3.2 算法

1. `files = collect_fortran_files(paths)`（`:39`）。
2. `manifest = _build_manifest(paths, args, files)`（`:40`）。
3. `write_json(work_dir, "manifest.json", manifest)`（`:42`）。
4. 打印 `Discovered N Fortran file(s)`（`:43`）。

`_build_manifest`（`:63-116`）逐文件：
- 编译数据库**只解析一次**：`cc_map = compile_command_map(Path(args.compile_commands))`（`:89-91`）。注释云云：逐文件调用曾使 LAPACK 6970 文件 × 2.9 MB 库约 4542 s，表现为卡死。
- `flags = cc_map.get(os.path.abspath(fpath), {})`（`:97-98`）。
- **format 判定**（`:101-104`）：`flags.fixed_format is True`→`"fixed"`；`is False`→`"free"`；`None`→按 `is_free_format(fpath)`（后缀）判 `"free"` 否则 `"fixed"`。
- 条目字段：`id = f"f{i+1:03d}"`、`path`（原样）、`abs_path`、`format`、`size_bytes`、`sha256`；`flags` 非空时追加 `flags`（`:105-115`）。

### 3.3 产物文件

| 文件 | 位置 | 格式 |
|---|---|---|
| `manifest.json` | `<work_dir>/` | 见 1.7 结构 |

### 3.4 错误路径

- 无 paths → `ConfigError("No input paths specified")`（`:35-36`）。
- `file_sha256` / `os.path.getsize` 对不可读文件会抛 `OSError`（未捕获）。

---

## 4. S2 — SURVEY（`src/steps/step_survey.py`）

### 4.1 输入（`main`，`step_survey.py:429-451`）

- 读 `<work_dir>/manifest.json`（`:440`）；空 → `PipelineError`（`:441-442`）。
- `files = [f["abs_path"] for f in manifest["files"]]`（`:444`）；空 → `PipelineError`（`:445-446`）。
- `--paths`/`--config`/`--force` 定义了但 `main` 不使用（`:432-434`）。

### 4.2 算法 — 纯正则/状态机，**不预处理**

`scan_file(filepath)`（`:137-180`）：
1. 读整个文件（`errors='replace'`），`is_free = is_free_format(filepath)`（后缀判定）。
2. `_preprocess_lines`（`:183-186`）对每行 `_clean_line`（`:71-99`）后丢掉空行：
   - free：截掉 `!` 注释（跳过字符串内 `!`）。
   - fixed：`s[0] in 'cC*!'` 视为注释返回 `""`；否则取 `s[6:]`（第 7 列起），再截 `!`。
3. 状态机（`:151-174`）识别 program unit 头、`END`、module 内 `CONTAINS`，收集 `common_blocks`/`calls`/`uses`。
   - 头识别用一组正则（`:42-68`）：`_RE_PROGRAM`/`_RE_SUBROUTINE`/`_RE_FUNCTION2`/`_RE_MODULE_H`/`_RE_PROGRAM_H`/`_RE_BLOCK_DATA`。
   - `_RE_END` 用负向先行排除 `end do/if/select/...`（`:43-44`）。
   - `_scan_unit_header`（`:204-227`）区分 module 与非 module；只有 module 令 `unit_type="module"`。
   - `_scan_end_line`（`:230-244`）处理 module-with-CONTAINS 的嵌套 END。
4. `calls`/`uses` 去重排序（`:177-178`）。

`build_survey(files)`（`:281-334`）：逐文件 `scan_file`，`_accumulate_file_survey`（`:360-398`）累积，最后组装 `cross_file`：
- `all_common_blocks`（block→[{file,vars}]）
- `all_subroutines`/`all_functions`/`all_modules`（排序列表）、`all_programs`
- `call_graph`（`{caller_file, callee}` 列表）
- `module_uses`（`{user_file, module}`）、`module_definers`（module→file）
- `common_topology`（`_build_common_topology`，`:401-410`：block→`{files,count}`）
- `module_relations`（`_build_module_relations`，`:413-426`：module→`{definer,users}`）
- `function_signatures`（name→[{file,params,return_type}]）

### 4.3 产物文件

| 文件 | 位置 | 结构 |
|---|---|---|
| `survey.json` | `<work_dir>/` | `{step:"survey", version, files:[per-file scan], cross_file:{...}}`（`:291-307`） |

**它如何影响后续步骤**：S5 fallback 读 `survey.json` 取每个失败文件的 COMMON block（`step_fallback.py:150,197-208`）。其余步骤（S3/S4/S6）不读 survey。

### 4.4 错误路径

- 无 manifest.json / manifest 空 → `PipelineError`。
- 单文件读失败→ `errors='replace'` 容错，不会中断。

---

## 5. S3 — PREPROC（`src/steps/step2_preproc.py`）

### 5.1 输入（`main`，`step2_preproc.py:809-852`）

- CLI：`--work-dir`、`--include-dir`（append）、`--fc`、`--force`（`:811-816`）。
- 读 `<work_dir>/manifest.json`（`:822`）。
- 逐文件（`:830-849`）：
  - 文件不存在 → stderr 警告并 `continue`（`:832-834`）。
  - `flags = FileCompileFlags.from_dict(finfo.get("flags", {}))`（`:836`）。
  - `include_dirs` = 先全局 `args.include_dir`，再追加 `flags.include_dirs` 中未重复者（`:837-841`）。
  - **`fc` 选择**（`:843`）：`finfo` 有 flags → `flags.compiler`；否则 `args.fc`。注释云云：镜像 `flags_for_file`。

### 5.2 算法（`preprocess_file`，`:678-766`）

顺序：
1. **把源文件自身目录插到 include 搜索路径最前**（`:696-698`）。
2. 读文件（`errors="replace"`，UTF-8）（`:700-701`）。
3. `fpp = _detect_fpp(raw_text)`（`:703`）：扫任一行 `line[:1] in 'Cc*!'` 且含 `NEEDS_NO_PREPROCESS` → `False`，否则 `True`（`:769-782`）。
4. **归一化行尾** CRLF/CR → LF（`:706-707`）。
5. **fixed-format 续行合并**（`:711-715`）：`is_fixed = _is_fixed_format(filepath) if fixed_format is None else fixed_format`；fixed 时 `_join_fixed_format(lines, fc, fpp)` 后 `text = "".join(joined)`。
6. **INCLUDE 内联**（`:718-719`）：`_inline_includes(text, filepath, include_dirs)`。
7. **C 预处理条件指令原样保留**（`:721-737` 注释区，无对应代码）：不评估 `#if`，交给 C++ 编译器。
8. **编码探测**（`:740-744`）：能 `encode("ascii")` → `"ascii"`，否则 `"utf-8"`。
9. `includes = _collect_include_names(text)`（`:747`，收 `INCLUDE '...'` 名）。
10. `line_map = _build_line_map(text, filepath)`（`:750`）。
11. 返回 dict（`:752-766`）。

### 5.3 fixed-format 关键子逻辑

| 函数 | 行 | 语义 |
|---|---|---|
| `_is_cpp_directive(line)` | `:20-47` | `line.startswith("#")` → 是 cpp 指令；指令不受列 1–72 规则约束 |
| `_is_fixed_format(filepath)` | `:51-106` | 后缀 `.f90/.f95/.f03/.f08`（含大写 `:56-57`）：若首字符 `c/C/*` 且词干**不是** Fortran C-关键字（`CONTAINS/CALL/...`，`:65-66`）/C-构造（`:67-68`）→ 判 fixed；否则默认 free。非上述后缀 → fixed。读文件 `OSError` → stderr 警告后回退后缀默认（`:96-103`） |
| `_strip_inline_comment(line)` | `:109-155` | 去 `!` 注释，跳过字符串与 Hollerith `nH...`（支持 `4 HRCOV` 空格式） |
| `_is_inside_string(text)` | `:158-202` | 末尾是否处在未闭合字符串；跳过 Hollerith 内容与 `''` 转义 |
| `_is_inside_hollerith(text, tail_padding=0)` | `:205-249` | 末尾是否处在未终止 Hollerith |
| `_expand_fixed_form_tabs(line, fc, truncate_at=0)` | `:252-301` | 展开 tab：ifort 每 tab 一列；gfortran 列 1–6 的 tab 把后一字符推到第 7 列（`:304-317`）；`_FIXED_FORM_COL_WIDTH = 72`（`:17`）截断 |
| `_normalize_fixed_lines(lines, fc)` | `:397-418` | 去 `$` 终止符（VMS）；cpp 指令整行原样不动（`:406-408`）；否则 tab 展开 + 列 72 截断；末部空行弹出 |
| `_analyze_fixed_line(line, result)` | `:421-453` | 逐行列分析：短行右补至 7；`cont_char = line[5]`；字符上下文补 filler 至 72 |
| `_join_fixed_format(lines, fc, fpp)` | `:456-498` | 合并续行：非空 col-6 为续行；字符串内续接含 filler，字符串外**直接拼接**（分裂标识符复原 `RDI+US → RDIUS`）；空白/注释行跳过不打断链 |
| `_merge_fixed_continuation` / `_strip_cont_filler` | `:333-394` | 续接合并与列 72 filler 处理；gfortran 保留 filler，ifort 无 `-fpp` 时剥除 |

### 5.4 INCLUDE 内联（`:503-675`）

- `_parse_include_line(line)`（`:516-555`）：识别 Fortran `INCLUDE 'x'` 与 cpp `#include "x"`（搜源目录）、`#include <x>`（仅 include dirs）。返回 `(fname, search_source_dir)`。
- `_resolve_include_line`（`:558-583`）：源目录优先（若 `search_source_dir`），再 include dirs。
- `_inline_includes`（`:587-675`）：递归内联、链式环检测（`chain` 集合，`:644-648`）。
  - **cpp `#include` 不可解析 → 记入 `unresolved`**（`:635-639`），文件判为转换失败。
  - **Fortran `INCLUDE` 不可解析 → 原样保留**（`:640-642`）。
  - 读失败 → 记 `{resolved_path:None, error}` 并保留原行（`:665-671`）。

### 5.5 产物文件

| 文件 | 位置 | 每文件字段（`:752-766`） |
|---|---|---|
| `preproc.json` | `<work_dir>/` | `preprocessed_text`, `includes`, `line_map`, `encoding`, `included_files`, `unresolved_includes`, `warnings`, `format`, `status`；外加 `id`, `source_path`, `flags`（`:846-848`） |

顶层 `{step:"preproc", files:[...]}`（`:825-828`）。

> **line_map 的真相**：`_build_line_map`（`:797-806`）生成的是**恒等映射**（`output_line == source_line == i`，`source_file == filepath`）。在 include 内联与续行合并之后，输出行号与原始行号其实已不再对应；此处仅逐行枚举 1..N。若下游把它当作精确 source map 会失真——**待确认**其消费者是否依赖此精度。

### 5.6 错误路径

- 读文件 `OSError`（格式探测阶段）→ stderr 警告 + 后缀默认（`:96-103`）。
- 不可解析 cpp `#include` → `status = "error"`，`unresolved_includes` 非空（`:765`），并在 S4 升级为转换失败。

---

## 6. S4 — PARSE（`src/steps/step3_parse.py`）

### 6.1 入口与输入

`main`（`:216-221`）只定义 `--work-dir`/`--force` 并调 `run_parse(work_dir, force)`。`--force` 未被 `run_parse` 使用。

`run_parse(work_dir, force=False, jobs=0)`（`:165-213`）：
- 读 `<work_dir>/preproc.json`，`files = preproc["files"]`（`:177-178`）。
- `jobs <= 0` → `jobs = min(cpu_count or 1, len(files))`（`:180-181`）。

### 6.2 算法 — 并行解析

- `jobs <= 1 or len(files) <= 1` → 串行 `[_parse_file_worker(f) for f in files]`（`:183-184`）。
- 否则 `multiprocessing.Pool(jobs).imap(_parse_file_worker, files, chunksize)`（`:186-197`）：
  - `chunksize = max(1, min(32, len(files)//(jobs*4)))`（`:191`）。注释云云：`Pool.imap` 比 `ProcessPoolExecutor.map` 快（~1.5 s vs ~10 s）。
  - 池不可用（`OSError/EOFError/BrokenPipeError`）→ 回落串行（`:195-197`）。
- 结果按输入顺序收集（`imap` 保序），使 `parse.json` 与串行逐字节一致（`:169-171` 注释云云）。

`_parse_file_worker(finfo)`（`:127-162`，模块级以便 pickle）：
- 若 `finfo["status"] == "error"`（预处理失败）→ 直接返回 error 结果，`errors = [f"unresolved #include: {d}" ...]`（`:139-146`）。
- 否则 `text = finfo["preprocessed_text"]`，按 `finfo["format"]`（`fixed`→不 free，`free`→free，缺失→按后缀）决定 `is_free`（`:148-156`）。
- `result = parse_file(text, source_path, is_free)`，附 `id`/`source_path`/`flags`（`:158-162`）。

`parse_file(file_text, source_file, free_format)`（`:87-124`）：
1. `FortranLexer(file_text, source_file, free_format).tokenize()`（`:90-91`）。
2. `DiagnosticCollector()`（`:94-95`）。
3. `FortranParser(tokens, source_file, diagnostics=dc).parse()`（`:98-101`）；`ParseError` 被就地捕获 → `units=[]` 且 `errors=[str(e)]`（`:102-107`），**单文件解析失败不中断整批**。
4. `units_dict = [ast_to_dict(u) for u in units]`（`:113`）。
5. `status = "error" if not units_dict and errors else "ok"`（`:116`）。

**AST 序列化（`ast_to_dict`，`:16-84`）**：dataclass 走 `_dataclass_to_dict`（`:36-69`），普通对象走 `_plain_to_dict`（`:72-84`）。均以 `__type__`（类名，或 `__dict__` 里的覆盖值）作判别名，`node_type` 写成枚举的 `.value`（整数）。

### 6.3 产物文件

| 文件 | 位置 | 结构 |
|---|---|---|
| `parse.json` | `<work_dir>/` | `{step:"parse", files:[{id, source_path, source_path, units:[dict AST], errors, diagnostics, warnings, status, flags}]}`（`:199-202`、`:118-124`） |

**多文件组织**：每个输入文件一个 `files[]` 条目，各自带 `units`（该文件的 program units 列表）；无跨文件合并。进程内时结果同时经 `_IN_PROCESS_RESULTS` 交给 S6（见 1.1）。

### 6.4 错误路径

- `preproc.json` 缺失 → `read_json` 抛 `PipelineError`。
- 单文件 `ParseError` → 该文件 `status="error"`，其余继续。
- 池启动失败 → 串行回落。

---

## 7. S5 — FALLBACK（`src/steps/step_fallback.py`）

### 7.1 输入（`main`，`step_fallback.py:139-177`）

- CLI：`--work-dir`、`--output-dir`、`--force`。
- 读 `<work_dir>/survey.json` 与 `parse.json`（`:150-151`）；任一为空 → `PipelineError`（`:152-153`）。

### 7.2 算法

`_collect_failed_files(parse_result)`（`:180-194`）：取所有 `status == "error"` 的文件，生成 `{id, source_path, filename, rel_base, errors}`。`rel_base` 由 `_rel_output_path`（`:30-52`）算——用 `src.output_layout.assign_dirs` 得到目录 `d`，`rel_base = f"{d}/{stem}"` 或 `stem`。

**无失败** → 写空 `fallback.json` 并返回（`:157-163`）。

**有失败** → 对每个失败文件 `_emit_fallback_file`（`:211-239`）：
- `func_names = _scan_source(source_path)`（`:113-136`）：正则扫 `subroutine`/带类型 `function`/裸 `function` 名，去重保序。
- `common_blocks = _collect_file_common_blocks(survey, src_filename)`（`:197-208`）：按 basename 匹配 survey 文件条目，取其 `common_blocks[].block`。
- 写 `.h`：`_fallback_header`（`:55-90`）——`#ifndef` 守卫、`#include "runtime/common.h"`、`runtime/abi_mangle.h`、`extern "C"` COMMON 数组声明（`extern char <name>_[]`）、`void F2C_ABI_PROC(<name>)(void);` 声明。
- 写 `.cpp`：`_fallback_cpp`（`:93-110`）——`#include "<rel_base>.h"` + 每个函数一个空体 `void F2C_ABI_PROC(<name>)(void) {}`。
- 落盘路径 `output_dir/<rel_base>.h` 与 `.cpp`（`:221-230`）。

### 7.3 产物文件

| 文件 | 位置 | 说明 |
|---|---|---|
| `fallback.json` | `<work_dir>/` | `{step:"fallback", files:[{file,header,source_path,functions,common_blocks}], total}`（`:171-175`、`:233-239`） |
| `<rel_base>.h` | `<output_dir>/` | ABI `extern "C"` 声明 + COMMON 外部引用 |
| `<rel_base>.cpp` | `<output_dir>/` | 空函数体占位 |

### 7.4 错误路径

- survey.json / parse.json 缺失 → `PipelineError`。
- 源文件缺失 → `_scan_source` 返回 `[]`（`:115-116`），不报错。

> **与 S6 的重叠**：S6 在转译后也会为失败文件写 fallback `.h`（`step6_transpile.py:127-145`），但**不写 `.cpp`**（`:143-144` 只打印 `[FAIL]`）。S5 与 S6 的 `.h` 用同一 `_fallback_header`（S6 直接 import S5 的函数，`step6_transpile.py:133`），落在同一路径。因此同一 `.h` 可能被写两次——**待确认**是否有意如此。

---

## 8. S6 — TRANSPILE（`src/steps/step6_transpile.py`）

### 8.1 入口与输入（`run_transpile`，`:265-353`）

签名：`(work_dir, output_dir, parse_result=None, int8=False, real8=False, fno_automatic=False, finit_local_zero=False, fc="gfortran", inplace=False, stop_after=None, pass_filter=None, bisect_limit=None, debug_pipeline=False, source_map=False, dump_ir=False, tree_roots=None)`（`:265-275`）。**无 `force` 形参。**

- 日志只初始化一次（模块级 `_RUN_TRANSPILE_LOG_SETUP` 闩，`:262,276-279`）。
- `parse_result is None` → `read_json(work_dir, "parse.json")`（`:281-282`）。进程内由 `run_step` 注入（见 1.1）。
- `_init_run`（`:244-254`）：读 `manifest.json` 建 `src_dir_map = {stem: dirname(path)}`；非 inplace 时 `makedirs(output_dir)`；`_bundle_runtime(output_dir)`。
- 从 parse_result 收集 `source_paths`（全部）与 `file_parse_ok`（`status=="ok"`）（`:286-294`）。

`_bundle_runtime(output_dir)`（`:20-49`）：把 `src/runtime` 软链到 `<output_dir>/runtime`，失败则 `copytree`（忽略 `.gch/.d/.o/.a/__pycache__`）。使生成代码可仅凭 `-I <output_dir>` 编译。

> **注释云云，代码未证实**：顶注（`:2`）称跑 "full 40-pass pipeline"。代码事实是 `create_full_pipeline()` 构造 42 个 pass（`pipeline_def.py:64-90`，`_PIPELINE_PASSES` 长度 42）。

### 8.2 跑 pass 级流水线（`_run_pipeline_and_report`，`:157-226`）

`config` 字典（`:174-179`）：`{"int_width": 8 if int8 else 4, "real_width": 8 if real8 else 4, "name_suffix": "_", "fortran_compiler": fc, "saveall": fno_automatic, "finit_local_zero": finit_local_zero, "source_map": source_map}`。

`ctx = PassContext.from_config(config)`（`:180`）——`PassContext` 定义在 `src/passes/infrastructure.py:182+`；随后设 `ctx.work_dir`、`ctx.output_dir`、`ctx.tree_roots`、`ctx.file_flags`（`id → FileCompileFlags`，`:181-188`）。

`pipeline = create_full_pipeline()`（`:189`），设：
- `pipeline.stop_after / pass_filter / bisect_limit`（`:190-192`）。
- `pipeline.time_passes = os.environ.get('F2C_TIME_PASSES','') not in ('','0')`（`:197`）。**环境变量而非 CLI**（注释云云：e2e/edd 深处构造 pipeline 无参数可传）。
- 若 `debug_pipeline`：`pipeline.debug=True`、`debug_dir=<output_dir>/pass_dumps`、`dump_ir`（`:198-201`）。

`pipeline_result = pipeline.run(ctx, parse_result, fail_fast=False)`（`:206`）。`fail_fast=False` 使单文件 lowering/校验失败不中断整批，EmitPass 仍为成功者发声（`:203-205` 注释云云）。异常 → `traceback.print_exc()` + `raise StepError`（`:207-211`）。

跑完后打印 `[HIR] N symbols, M implicit vars, K entry points`（`:222-225`）。

**pass 级控制语义（`infrastructure.py`）**：
- `pass_filter`：`if self.pass_filter not in p.name: continue`（`:534`）——只跑名字含子串者；且过滤激活时缺失依赖降级为警告而非硬失败（`:609-616`）。
- `stop_after`：同名 pass 跑完 `break`（`:566-567`）。
- `bisect_limit`：`ran >= bisect_limit` 时 `break`（`:568-569`）。
- `debug`：每 pass 前 `_dump_debug_snapshot`（`:543-544`），文件名 `pass_{idx:02d}_{name}.json` 写到 `debug_dir`（`:682-683`）；`dump_ir` 决定是否序列化完整 HIR/CppIR 树（`:669-678`）。
- AST 清理：`purge_ast_after_n_passes=8`（`pipeline_def.py:88`）在 Phase 1 末销毁 raw AST（`infrastructure.py:621-627`）。

### 8.3 收集产物与错误（`_collect_emitted_and_errors`，`:229-241`）

- `emitted = ctx._emitted`（源路径 → `{cpp, h, map?}`），`shared = ctx._shared_headers`（`infrastructure.py:297-298`）。
- errors = `ctx._lower_errors`（`infrastructure.py:299`）∪ 「parse-ok 但无 emitted」的源（`:237-240`）。
- **HIR gate 归因**（`:317-332`）：扫 `dc.errors()` 中 `code ∈ {H007, H008, E_CODEGEN_TYPE}` 的诊断，按 `d.location.file` 归到具体文件，追加为该文件的 error（前缀 `"HIR gate: "`，E_CODEGEN_TYPE 无前缀）。只失效**受影响文件**，其余文件保持独立。

### 8.4 落盘（`_write_output_files`，`:69-125`）

- `subdirs = _output_subdirs(emitted.keys(), source_paths, tree_roots)`（`:52-66`）——用 `src.output_layout.assign_dirs` 求每个源相对其树根的目录。
- 对每个 `emitted` 项（`sp` 为源路径）：
  - `sp in failed_sources` → 跳过（只留 fallback `.h`，`:91-92`）。
  - 非 inplace：`d = subdirs.get(Path(sp).resolve(), "")`；写 `<output_dir>/<d>/<base>.cpp` 与 `.h`（`:97-103`）。
  - inplace：写 `src_dir_map.get(base)` 目录下（`:104-106`）。
  - 若 `src["map"]` 非空 → 额外写 `<base>.map.json`（`:114-119`，`json.dump(..., indent=1)`）。
- `_write_fallback_headers(errors, ...)`（`:127-145`）：失败文件写 `.h`（复用 S5 的 `_fallback_header`/`_scan_source`/`_rel_output_path`），不写 `.cpp`，打印 `[F2C_ERROR]`。
- `_write_shared_headers(shared, ...)`（`:147-155`）：把 `ctx._shared_headers` 的各文件写到 `output_dir` 根。

### 8.5 产物文件

| 文件 | 位置 | 说明 |
|---|---|---|
| `<dir>/<stem>.cpp` / `.h` | `<output_dir>/` | 每个成功转换的源一一对应（`<dir>` 由 output_layout 决定） |
| `<dir>/<stem>.map.json` | `<output_dir>/` | 仅当 emitted 项带 `map`（`--source-map` 时由 pipeline 产生，待确认具体字段） |
| `<rel_base>.h` | `<output_dir>/` | 失败文件的 fallback 头（无 `.cpp`） |
| `<shared 文件>` | `<output_dir>/` 根 | `ctx._shared_headers` 内容 |
| `runtime/` | `<output_dir>/` | 指向 `src/runtime` 的软链（或拷贝） |
| `pass_dumps/pass_NN_<name>.json` | `<output_dir>/` | 仅 `--debug-pipeline` |
| `generate.json` | `<work_dir>/` | `{files:[{file,header,cpp_source,header_source}], shared:{...}, diagnostics:{...}}`（`:347-349`、`:121-124`） |

**关键点**：`generate.json` 里 `files[]` 的 `file`/`header` 只是 **basename**（`f"{base}.cpp"`，`:122`），不含子目录；实际落盘路径由 `subdirs` 决定。下游若只读 `generate.json` 会丢失目录信息。

### 8.6 错误路径

- pipeline 抛异常 → `StepError`。
- 单文件失败 → 记入 errors、写 fallback 头、不写 `.cpp`；整批继续（`fail_fast=False`）。

---

## 9. S7 — PACKAGE（`src/steps/step7_package.py`）

### 9.1 输入

`main`（`:12-46`）：CLI `--work-dir`/`--output-dir`/`--force`（`--force` 未用）。读 `<work_dir>/generate.json`（`:21`）。

### 9.2 算法

构造 `report`（`:27-42`）：
- `timestamp` = 当前 UTC ISO8601（`Z` 结尾，`:29`）。
- `summary.total_files = converted = len(generate_result["files"])`（`:35-36`）。
- **`failed = 0`、`warnings = 0` 是硬编码常量**（`:37-38`），不来自实际统计。
- 顶层 `config = {}`、`files = []`、`common_blocks = []`（`:30,40-41`）。

### 9.3 产物文件

| 文件 | 位置 | 说明 |
|---|---|---|
| `f2c_report.json` | `<work_dir>/` **仅此一处** | 报告；注释云云：report 是诊断非构建输入，故不污染 output dir（`:23-26`） |

`--output-dir` 在此步只被打印（`:46`），不写任何文件。

> **注意**：`summary.failed` 恒为 0，即使 S6 有失败文件。若消费者用它判定成败会得到假通过——**代码事实**，不是缺陷声明。

---

## 10. `src/compile_commands.py` — 编译数据库权威解析

### 10.1 数据类

`FileCompileFlags`（`:23-55`）字段与默认：

| 字段 | 类型 | 默认 |
|---|---|---|
| `compiler` | `str` | `"gfortran"` |
| `int_width` | `int` | `4` |
| `real_width` | `int` | `4` |
| `fno_automatic` | `bool` | `False` |
| `finit_local_zero` | `bool` | `False` |
| `fixed_format` | `bool \| None` | `None` |
| `include_dirs` | `list[str]` | `[]` |

`as_dict()`（`:34-43`）/ `from_dict()`（`:45-55`）对称。

`CompileCommand`（`:58-62`）：`file: Path`、`directory: Path`、`flags: FileCompileFlags`。

### 10.2 `${TREE}` 接口（来自 ALCorpora）

`from alcorpora.tree_anchor import TREE, expand_tree`（`compile_commands.py:17`）。

- `TREE = '${TREE}'`（`tree_anchor.py:21`）：指"该构建被采集时所在的树"。
- `expand_tree(text, tree)`（`tree_anchor.py:55-84`）：**单趟左到右**替换占位符（新引入的 `$` 不再重扫）；裸 `$`（非占位符也非 `$$`）→ `raise ProtocolError`（`tree_anchor.py:69-71`）；`$$`→字面 `$`。
- 反向 `escape_tree`（`tree_anchor.py:87-122`）以整路径分量匹配（`/treehouse` 不等于 `/tree`）。

`_tree_expand(text, tree_root, path)`（`compile_commands.py:74-93`）：文本含 `TREE` 时，`tree_root is None` → `raise ValueError`（拒绝而非透过，因为把 `${TREE}` 当相对路径会得到"看似合理但不存在"的路径）。

### 10.3 解析（`parse_compile_commands`，`:127-213`）

1. `_entries_of(data)`（`:96-124`）：接受**裸数组**（标准 `compile_commands.json`）或**对象**（private protocol：取 `compile_commands`，回退旧拼写 `compilation`）；都没有 → `ValueError`。
2. 逐条目（`:150-212`）：
   - `file_text = entry['file']`；空则跳过。
   - `directory` 由 `entry['directory'] or '.'` 经 `_tree_expand`；非绝对则相对 `path.resolve().parent`。
   - `file` 经 `_tree_expand`；非绝对则相对 `directory`。
   - **后缀 ∈ `FORTRAN_EXTS`（`:19-20`）才收**，其余丢弃。
   - 参数：优先 `entry['arguments']`；否则 `shlex.split(entry['command'])`（`:164-171`）。
   - flag 扫描（`:173-208`，**后者覆盖前者**）：`-i8/-fdefault-integer-8`、`-i4/...`、`-r8/-fdefault-real-8`、`-r4/...`、`-fno-automatic/-save`、`-fautomatic`、`-finit-local-zero`、`-ffixed-form/-fixed`、`-ffree-form/-free`、`-I<dir>` 与 `-I <dir>`。
   - `compiler` 由 `_compiler_from_argv0(args[0])`（`:65-71`）：含 `ifort/ifx`→`"ifort"`，含 `gfortran`→`"gfortran"`，否则 `"gfortran"`。

### 10.4 `compile_command_map(path)`（`:216-218`）

返回 `{绝对源路径: FileCompileFlags}`——S1 discover 用它一次建表（`step1_discover.py:89-91`）。

### 10.5 它如何决定"源文件在哪/怎么编"

- **文件在哪**：`file` 字段（可带 `${TREE}`）+ `directory` 基准解析为绝对路径。协议必须是"可重放"的，`${TREE}` 让路径指向采集树之外的新树。
- **怎么编**：只提取 alforce 关心的 7 类信息（文件列表、编译器身份、include 路径、整/实默认宽度、SAVE 相关、fixed/free），其余命令行参数忽略（模块 docstring `:6` 云云，与代码一致）。

> **风险代码事实**：`parse_compile_commands` 必须给 `tree_root` 才能读含 `${TREE}` 的协议；而 `_resolve_input_paths`（`pipeline.py:352-355`）枚举路径时**不传** `tree_root`，因此 `--compile-commands <protocol>` 而无路径会 `ValueError`。而 S1 的 `compile_command_map(Path(args.compile_commands))`（`step1_discover.py:89-91`）**同样不传 `tree_root`**——即 discover 也无法直接消费含 `${TREE}` 的协议（除非调用方另给 `--tree-root` 并另有通路，**待确认**）。

---

## 11. `src/output_layout.py` — 输出目录唯一规则

### 11.1 规则

**源文件相对"包含它的那棵树的根"的路径**（模块 docstring `:8-12`）：

```
mis/a.f        -> "mis"        （单层语料）
EMG/EMG1/x.f90 -> "EMG/EMG1"   （嵌套语料）
u.f            -> ""           （树根处，扁平）
```

### 11.2 函数

| 函数 | 行 | 语义 |
|---|---|---|
| `assign_dirs(sources, roots=None)` | `:52-82` | 每个源 → 输出目录。`roots` 缺省取各源父目录的 `commonpath`（单树情形）。`_owning_root`（`:105-112`）取**最长**包含该源的根；无根则退回"直接父目录名"。`rel.as_posix()` 为 `''`/`'.'` 时归 `''` |
| `final_dirs(sources, roots=None)` | `:85-102` | 同 `assign_dirs`，唯树根扁平情形用**根自身名**而非 `''`（供状态键与 `cpp_candidates` 布局） |
| `roots_from_compile_commands(cc_path, *, tree_root=None)` | `:115-148` | 从数据库推两棵树：**构建树** = 条目 `directory` 集合；**语料树** = 构建树之外文件目录的 `commonpath` |
| `find_repo_root(start)` | `:151-165` | 向上找含 `.git` 或 `.github/` 的目录；问文件系统而非 git |
| `stem_key(source, dirs)` | `:168-180` | 状态/输出键 `"<dir>/<name>.<ext>"`；`dirs` 可为源键或 stem 键 |

### 11.3 在管线中的使用点

| 使用点 | 调用 | 代码 |
|---|---|---|
| S5 fallback 的 `rel_base` | `assign_dirs([src], tree_roots)` | `step_fallback.py:44-52` |
| S6 落盘子目录 | `assign_dirs(paths, tree_roots)` | `step6_transpile.py:52-66` |
| S6 fallback 头路径 | `_rel_output_path`（即 assign_dirs） | `step6_transpile.py:136` |
| roots 供给 | `--tree-root`（可重复）经 `ctx.tree_roots` | `pipeline.py:281-283`、`step6_transpile.py:183` |

> **代码事实**：`assign_dirs` 键是 `Path.resolve()`（`:68`）；S6 查表时对 `sp` 先 `.resolve()`（`step6_transpile.py:99`）。若调用方给未 resolve 的拼写会查不中，故 S6 显式 resolve。

---

## 12. 产物文件总表

| 步骤 | 产物 | 位置 | 格式 | 生产代码 |
|---|---|---|---|---|
| S1 discover | `manifest.json` | work_dir | JSON：文件清单 + 元数据 | `step1_discover.py:42` |
| S2 survey | `survey.json` | work_dir | JSON：结构普查 + 跨文件 | `step_survey.py:449` |
| S3 preproc | `preproc.json` | work_dir | JSON：预处理文本 + line_map | `step2_preproc.py:851` |
| S4 parse | `parse.json` | work_dir | JSON：dict AST per file | `step3_parse.py:208` |
| S5 fallback | `fallback.json` | work_dir | JSON：回退清单 | `step_fallback.py:159/176` |
| S5 fallback | `<rel_base>.h` / `.cpp` | output_dir | C++ fallback 存根 | `step_fallback.py:223/229` |
| S6 transpile | `<dir>/<stem>.cpp` / `.h` | output_dir | 转译产物 | `step6_transpile.py:108-113` |
| S6 transpile | `<dir>/<stem>.map.json` | output_dir | 仅当 emitted 带 `map` | `step6_transpile.py:117-118` |
| S6 transpile | `runtime/` | output_dir | 软链或拷贝 `src/runtime` | `step6_transpile.py:41/48` |
| S6 transpile | `pass_dumps/pass_NN_<name>.json` | output_dir | 仅 `--debug-pipeline` | `infrastructure.py:682-683` |
| S6 transpile | `generate.json` | work_dir | JSON：产物清单 + 诊断 | `step6_transpile.py:349` |
| S7 package | `f2c_report.json` | work_dir | JSON 报告 | `step7_package.py:44` |

**step marker（完成判定）**：`manifest.json`→survey.json→preproc.json→parse.json→fallback.json→**generate.json**→f2c_report.json（`pipeline_utils.py:106-116`）。

---

## 13. 错误路径总表

| 触发 | 抛出/行为 | 代码 |
|---|---|---|
| 无输入路径（且无 `--from-step`） | `ConfigError` | `pipeline.py:428-429` |
| `--project` 扫描无 Fortran 文件 | `ConfigError` | `pipeline.py:338-339` |
| `--single` 文件不存在 | `ConfigError` | `pipeline.py:348-349` |
| 子进程步骤非零退出 | `StepError(step, code)` | `pipeline.py:140` |
| 顶层未捕获 | 打印 `[ERROR]`，`sys.exit(code)` | `pipeline.py:468-470` |
| S1 无 paths | `ConfigError` | `step1_discover.py:35-36` |
| S2 无 manifest / manifest 空 | `PipelineError` | `step_survey.py:441-446` |
| S3 不可解析 cpp `#include` | `status="error"`（不抛） | `step2_preproc.py:765` |
| S4 `preproc.json` 缺 | `PipelineError`（read_json） | `pipeline_utils.py:63` |
| S4 单文件 `ParseError` | 该文件 `status="error"`，不中断 | `step3_parse.py:102-107` |
| S4 进程池不可用 | 串行回落 | `step3_parse.py:195-197` |
| S5 survey/parse 缺 | `PipelineError` | `step_fallback.py:152-153` |
| S6 pass 流水线抛异常 | `StepError` | `step6_transpile.py:207-211` |
| S6 单文件 lowering/gate 失败 | 记 error，写 fallback 头，不写 `.cpp` | `step6_transpile.py:127-145` |
| `--clean` / `--status` 未给 `-w` | `Path(None)` → `TypeError`（疑似缺陷） | `pipeline.py:218`、`pipeline_utils.py:126` |

---

## 14. 待确认清单

1. `--clean` / `--status` 无 `-w` 时 `Path(None)` 崩溃是缺陷还是要求显式 `-w`（§1.5）。
2. `_build_step_cmd` 的 transpile 子进程分支（含 `--tree-root` 等）在 transpile 恒 in-process 时是否死码（§1.2）。
3. `preproc.json` 的 `line_map` 恒等映射是否被下游按精确 source map 消费（§5.5）。
4. S5 与 S6 对同一失败文件重复写 `.h` 是否有意（§7.4）。
5. `generate.json` 的 `files[].file/header` 只存 basename，下游如何获得子目录（§8.5）。
6. `f2c_report.json` 的 `summary.failed` 恒 0 是否被消费者当作判据（§9.3）。
7. `parse_compile_commands` 消费含 `${TREE}` 协议所需的 `tree_root` 在 discover 路径上由谁提供（§10.5）。
8. `step6_transpile.py:2` docstring "40-pass" 与代码 42 pass 的措辞不一致（§0.1）。
