# Fix: `1H1` Hollerith Carriage Control in Standalone FORMAT

## Problem

When a Fortran FORMAT consists solely of a `1H1` hollerith constant like `FORMAT (1H1)` (used as page-eject carriage control), the deepf2c generator incorrectly converts it to a bare `'1'` string literal.

The generator's `_convert_hollerith` method:
1. Converts `(1H1)` → `(1)` by replacing the `1H` prefix with just `1`
2. Strips the outer parentheses → inner = `1`
3. Checks that `1` has no format specifiers, slashes, or commas
4. Returns `'1'` — a bare string without parentheses

This produces `f2c::write(6, "1")` in the generated C++. The runtime's `fortran_format_to_printf("1")` cannot parse `"1"` as a valid format, producing an empty output (just a newline), instead of the expected `'1'` character.

The correct output should be `f2c::write(6, "(1H1)")` — preserving the parentheses. The runtime already handles `(1)` correctly via its format parser (the `default:` case outputs the character `'1'`).

## Files Changed

| File | Change |
|------|--------|
| `src/codegen/generator.py` | In `_convert_hollerith`, check if the stripped inner content is a bare number (digits only). If so, return the original format with parentheses intact instead of unwrapping it to a quoted string. |
| `tests/gap_alg19_carriage.f` | New gap test: exercise standalone `(1H1)` and compound `(1H1, ...)` formats. |
| `todo.md` | Auto-generated update. |

## Root Cause

In `generator.py:14352-14359`:

```python
if result.startswith('(') and result.endswith(')'):
    inner = result[1:-1]
else:
    inner = result
has_fmt = bool(re.search(r'\d+[ifedalgx]|[ifedalg]\d+', inner, re.IGNORECASE))
if inner and not has_fmt and '/' not in inner and ',' not in inner:
    return f"'{inner}'"
return result
```

After converting `(1H1)` → `(1)`, `inner = "1"`. Since `1` passes all checks (no fmt, no `/`, no `,`), it returns `'1'` — a bare `1` without format parentheses.

## Fix

Added a check: if `inner` is a bare number (digits only), the Hollerith conversion should not strip the parentheses. The original `(1H1)` format is preserved, allowing the runtime to parse it correctly.

```python
if inner.lstrip('-').isdigit():
    return result  # preserve original (1H1) form
```

## Validation

- `python3 run.py gap_alg19_carriage --int8` → PASS
- `python3 run.py --int8` → 96% passed (29 pre-existing failures, no regression)
- The `gap_alg19_carriage` gap test correctly identifies the issue before the fix and passes after.
