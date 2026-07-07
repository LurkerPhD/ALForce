# SELECT CASE — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 3 specs

## 1. Overview

```fortran
SELECT CASE (EXPR)
CASE (1, 3:5)
  ...
CASE DEFAULT
  ...
END SELECT
```

## 2. Parser

### CASE Values
- `CASE (value)` — single value
- `CASE (low:high)` — range
- `CASE (:high)` — up to high
- `CASE (low:)` — from low
- `CASE DEFAULT` — catch-all

## 3. Code Generation

```cpp
f2c_integer _sel = expr;
if (_sel == 1 || (_sel >= 3 && _sel <= 5)) {
    ...
} else {
    ...
}
```

For large case sets with ranges, generated as if-else chain.
For simple integer cases, `switch` may be used.
