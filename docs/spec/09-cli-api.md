# DeepF2C — CLI / API Reference

## 1. Regression Runner: `python3 scripts_v2/test.py`

Builds Fortran reference binaries + runs deepf2c + builds C++ + compares
stdout via CTest.

```
python3 scripts_v2/test.py list
python3 scripts_v2/test.py run [test_names...] [options]
python3 scripts_v2/test.py update [options]
python3 scripts_v2/test.py report
```

| `run` option | Effect |
|------|--------|
| `names` | Test names to run (default: all) |
| `-j / --jobs N` | Parallel build jobs (default 16) |
| `--filter STR` | Run tests whose name contains STR |
| `-i 4` / `-i 8` | Filter by integer size (default: both) |
| `--fc FC` | Filter by compiler (`gfortran` / `ifort`, default: both) |
| `--cc CC` | C++ compiler (default `g++`) |
| `--kind KIND` | Filter by test kind |
| `-m debug\|release` | Build mode (default release) |
| `-v / --verbose` | Verbose output |

`update` runs all configs and reconciles `todo_v2.yml`; `report` summarizes
`tests/cache/results/`.  `BLACKLIST` / `tests/blacklist.json` is
user-controlled — never touch.

## 2. Transpiler Pipeline: `python3 scripts_v2/run_pipeline.py`

Single-file / project conversion.  See `src/pipeline.py`.

| Flag | Effect |
|------|--------|
| `paths` | Input files/dirs/globs or a JSON config |
| `-c / --config JSON` | Project config (`source_dirs`, `target_dir`) |
| `--project DIR` | Scan a project directory recursively |
| `--manifest JSON` | Manifest file (with `--project`) |
| `--single FILE` | Treat file's parent dir as project root |
| `-o / --output-dir DIR` | Output (default `.f2c_output`) |
| `-w / --work-dir DIR` | Intermediates (default `<output>/.f2c_work`) |
| `--from-step / --to-step / --step S` | Run a subset of pipeline stages |
| `-f / --force` | Re-run even if step already done |
| `--dry-run` | Show what would be done |
| `--status` | Show current pipeline progress |
| `--clean` | Clean intermediate files |
| `--int8` / `--real8` | Fortran `-i8` / `-r8` flags |
| `--fc NAME` | Fortran compiler (default gfortran) |
| `--fno-automatic` | Fortran `-fno-automatic` (locals → static) |
| `--inplace` | In-place conversion |
| `--include-dir DIR` | Additional include directories |
| `-q / --quiet` | Suppress non-error output |

Pipeline stages: `discover → survey → preproc → parse → fallback → analyze →
transform → generate → package`.

## 3. Agent / TDD Loop: `python3 scripts_v2/tdd_loop.py`

Reads `todo_v2.yml`, invokes the configured agent per open entry, runs full
regression, commits `src/` fixes on PASS.

| Flag | Effect |
|------|--------|
| `--agent PROFILE` | Agent profile from `config.json["agent"]` |
| `--entry ID` | Focus on one open entry |
| `--commit ID` | Manually record a verified commit |
| `--reopen ID` | Reopen a skipped entry |
| `--max-iterations N` | Global entry limit (default 100) |
| `-j / --jobs N` | Parallel build jobs (default 16) |

## 4. Agent Runner: `python3 scripts_v2/util/agent_runner.py`

Builds/executes the agent command from `config.json["agent"]` profiles.

- Library API: `from agent_runner import run_agent; run_agent(prompt, agent="opencode2")`
- CLI: `python3 scripts_v2/util/agent_runner.py "prompt" [--agent opencode1]`

## 5. EDD Loop: `python3 scripts_v2/edd_loop.py`

Production-driven incremental Fortran→C++ replacement.

| Flag | Effect |
|------|--------|
| `-c / --config JSON` | Project config (required) |
| `--action f2c\|prod` | Pipeline action |
| `--reset` / `--resume` / `--retry` | State control |
| `--fresh` | Wipe target dir |
| `-k / --keep-going` | Continue after failures |
| `--fix` | Auto-fix failures via agent |
| `--agent PROFILE` | Agent profile |
| `-i / --incremental` | Preserve `.o` files |
| `-s clean\|overwrite\|rotate` | Build strategy |
| `-j N` | Parallel jobs |
| `-m debug\|release` | Build mode |
| `--advance N` | Step N stems |

`f2c_state.json` is the system state — only `edd_loop.py` may modify it.

## 6. Python API

```python
from src.pipeline import run_pipeline
from src.passes.pipeline_def import create_full_pipeline
from src.passes.infrastructure import PassContext, PassPipeline
```

- `create_full_pipeline()` — the canonical 38-pass pipeline
- `PassPipeline.run(ctx, parse_result, fail_fast=...)` — execute passes
- `PassContext.from_config(config)` — build context from project config

## 7. Unit Tests

```
python3 -m pytest tests/unit          # 672 tests (with coverage)
python3 scripts_v2/test.py --filter NAME  # targeted e2e regression
```
