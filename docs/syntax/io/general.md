# I/O General — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 54 specs (general I/O)

## 1. Unit Numbers

| Unit | Purpose |
|------|---------|
| 5 | Standard input (stdin) |
| 6 | Standard output (stdout) |
| 0 | Standard error (ifort extension) |
| 1-99 | User-defined file units |

## 2. Runtime I/O System

DeepF2C runtime provides:
- `f2c::fopen()` / `f2c::fclose()` — file management
- `f2c::write()` / `f2c::read()` — formatted/list-directed I/O
- `f2c::fwrite()` / `f2c::fread()` — unformatted/binary I/O
- `f2c::inquire_file()` / `f2c::inquire_unit()` — metadata queries

## 3. Carriage Control
- Column 1 of formatted output consumed as control character
- ` ` (space) → single space (default)
- `0` → double space
- `1` → new page (form feed)
- `+` → no advance (overprint)

## 4. Direct Access I/O
```fortran
OPEN(UNIT=10, ACCESS='DIRECT', RECL=256)
WRITE(10, REC=N) data
READ(10, REC=N) data
```
→
```cpp
f2c::fseek(fp, (n-1)*record_len, SEEK_SET);
f2c::fwrite(data, record_len, 1, fp);
```

## 5. NAMELIST I/O
```fortran
NAMELIST /NLIST/ A, B, C
READ(5, NLIST)
WRITE(6, NLIST)
```
→ Runtime parses/generates `&NLIST A=1.0 B=2.0 ... /` format.
