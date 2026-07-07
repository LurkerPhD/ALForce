# FORMAT Statement — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 21 + 2 specs

## 1. Overview

FORMAT defines output/input layout using edit descriptors.

```fortran
FORMAT(F10.4, 2I5, A20, 1P5E12.4)
```

## 2. Edit Descriptors

| Category | Descriptors | Example |
|----------|------------|---------|
| Fixed numeric | `I` `F` `E` `D` `G` `L` `A` | `F10.4` |
| Variable-width | `Iw.m` with zero width | `I0` |
| Scale factor | `kP` | `1P` |
| String | `'text'` `"text"` `H...` | `'Result='` |
| Position | `T` `TL` `TR` `X` `SP` `SS` `BN` `BZ` | `10X` |
| Repetition | `n(...)` | `3(F5.2, I3)` |
| Slash | `/` | New record |
| Zero-width I/O | `:` | Conditional termination |
| Complex | `2F10.4` | Real+Imag pair |
| S/SP/SS | | Plus sign control |

## 3. Parser

### Format String Parsing
FORMAT statement body parsed as a mini-language:
```
FORMAT → descriptor [, descriptor] ...
descriptor → [repeat] edit-descriptor
repeat → integer | *
```

### H Descriptor
`nHtext...` — n characters following H are literal text. Legacy feature.

### Inline Format
```fortran
WRITE(6, '(F10.4, I5)') X, N
```
Character constant as format → parsed as format string.

## 4. Code Generation

### Stored Format
```cpp
static const char* fmt_100 = "F10.4, I5";
f2c::write(6, fmt_100), x, n;
```

### Runtime Format Matching
Runtime matches format descriptors to variable types in the I/O list.
Mismatch → undefined behavior (matches Fortran semantics).

## 5. Edge Cases

### 1H1 / Carriage Control
```fortran
WRITE(6, '(1H1)')   → page eject
WRITE(6, '(1H0)')   → double space
WRITE(6, '(1H )')   → single space
```
Fortran carriage control characters consumed by runtime, not emitted.

### Zero-Width I
`I0` → variable-width integer, minimum needed. Supported via runtime descriptor.

### Implicit Format Repeat
When I/O list exceeds format descriptors, format wraps (implied repeat).
