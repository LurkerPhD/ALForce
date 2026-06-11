# List-Directed Real Formatting

## Overview

Fortran's list-directed output (`write(*, *) val`) for REAL values uses a specific
formatting algorithm that differs from C's `printf("%g")`. This document describes
the implementation in `runtime/write.h`.

## Format Specification

### Single Precision (REAL\*4 / real(kind=4))

- **Significant digits**: 9
- **Field width**: 17 characters
- **E/F format threshold**: E for |val| < 0.1 or |val| >= 10^9
- **E format**: ` d.ddddddddE±ee` (14 chars) right-aligned in 17-char field
- **F format (< 1)**: ` 0.ddddddddd    ` (2 + 11 + 4 = 17 chars)
- **F format (>= 1)**: ` iii.dddddd    ` (3 + 10 + 4 = 17 chars)
- **Exponent**: uppercase `E`, 2-digit with sign (e.g., `E-30`, `E+09`)
- **Trailing spaces**: 4 for F format

### Double Precision (REAL\*8 / double precision)

- **Significant digits**: 17
- **Field width**: 26 characters
- **E/F format threshold**: E for |val| < 0.1 or |val| >= 10^17
- **E format**: ` d.dddddddddddddddE±ddd` (23 chars) right-aligned in 26-char field
- **Exponent**: uppercase `E`, 3-digit with sign (e.g., `E-030`, `E+017`)

## Implementation

The function `fortran_list_real<SigDigits>(double val)` in `runtime/write.h`
implements the formatting. It is templated on `SigDigits` (9 for float, 17 for double).

The algorithm:
1. Determine E or F format based on |val|
2. For E format: normalize mantissa to [1.0, 10.0), format with `(SigDigits-1)` decimal places
3. For F format: format with exactly `SigDigits` significant digits, right-aligned in field

## Integer Exponentiation

The `**` operator with integer exponent is implemented as `f2c::pow_int()` in
`runtime/intrinsics.h` using binary exponentiation matching gfortran's `__powidf2`.

## Comparison

The test runner (`run.py`) normalizes numerical output to 15 significant digits
(`:.15g`) to absorb ULP-level differences between Fortran and C++ math libraries.
