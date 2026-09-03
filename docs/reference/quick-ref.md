# Quick Reference

## Test Runner

```bash
python3 scripts_v2/test.py run <name>        # Single test
python3 scripts_v2/test.py run --filter common
python3 scripts_v2/test.py run -i 8          # 8-byte integer config
python3 scripts_v2/test.py run --fc gfortran # Use gfortran only
python3 scripts_v2/test.py run -j 16         # Parallel build
python3 scripts_v2/test.py run               # Full regression
python3 scripts_v2/test.py update            # Run all + write todo_v2.yml
python3 scripts_v2/test.py report            # Summarize saved results
```

## Pipeline

```bash
pypy3 scripts_v2/run_pipeline.py path/to/source.f
pypy3 scripts_v2/run_pipeline.py src/ --to-step parse
```

## NASTRAN-95

```bash
./scripts_v2/build_nastran_manual.sh -r -b /path/to/build
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py -x <nastran_binary>
pypy3 scripts_v2/edd_loop.py resume -c f2c_nastran95.json -a edd
```

## Utilities

```bash
python3 scripts_v2/test.py update  # Generate todo_v2.yml from latest results
python3 scripts_v2/test.py report  # Summarize tests/cache/results/
```

## Critical Rules Checklist

- [ ] Full regression passes (`python3 scripts_v2/test.py run`)
- [ ] `f2c_state.json` NOT modified manually
- [ ] `tests/blacklist.json` NOT modified
- [ ] NASTRAN benchmark shows `PASS: 129, FAIL: 0`
- [ ] Commit message includes `Co-authored-by: Copilot <...>`
