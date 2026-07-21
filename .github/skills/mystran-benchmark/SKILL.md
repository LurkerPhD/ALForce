# MYSTRAN Benchmark Skill

Runs the MYSTRAN verification test suite and reports results.

## Usage

```bash
# Full test suite
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x path/to/mystran

# Single deck directory
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x path/to/mystran --deck-dir vic/01

# Verbose output
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x path/to/mystran -v
```

## Test Structure

Validation suite from `MYSTRAN_Validation/`:

| Component | Count |
|-----------|-------|
| Test decks | 623 `.bdf` / `.DAT` files |
| Reference outputs | 424 `.F06` files |
| Test definitions | 3189 test cases |
| Known failures | 28 (LANCZOS, CHEXA) |
| Real baseline failures | ~6 (CELAS stress, CBAR bug) |

## Test Types

- **Individual values**: compare specific f06 field values with tolerance
- **Bulk comparison**: compare entire f06 output files
- **KNOWNFAIL**: expected failures (inverted — must fail to count as PASS)

## Output Format

```
PASS: N, FAIL: M, TOTAL: T
```
