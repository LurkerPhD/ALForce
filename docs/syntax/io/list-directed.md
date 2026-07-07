# List-Directed I/O — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 3 specs

## 1. Overview

List-directed I/O uses `*` as format specifier:
```fortran
WRITE(6, *) X, Y
READ(5, *) X, Y
```
Runtime determines formatting/parsing based on data types.

## 2. Output Formatting
- REAL: F or E format based on magnitude
- INTEGER: I format, width by value
- LOGICAL: T or F
- CHARACTER: no quotes
- COMPLEX: `(re, im)`

## 3. Column Width Management

**Bug**: List-directed output overflows 80-column limit. Runtime tracks
column position and inserts newline (`/`) when needed. Width estimation
for COMPLEX differs between `f2c_complex` (36) and `f2c_dcomplex` (48).

## 4. Runtime Implementation

```cpp
// write.h: Fortran_list_real, Fortran_list_complex, etc.
// Each has a width_estimate() method for column tracking.
```
