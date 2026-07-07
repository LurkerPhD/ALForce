# File Operations — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 14 specs

## 1. OPEN Statement

```fortran
OPEN(UNIT=10, FILE='data.txt', STATUS='OLD', ACCESS='SEQUENTIAL',
     FORM='UNFORMATTED', IOSTAT=ios, RECL=256)
```

### Options
| Keyword | Values |
|---------|--------|
| FILE | filename string |
| STATUS | 'OLD', 'NEW', 'SCRATCH', 'UNKNOWN', 'REPLACE' |
| ACCESS | 'SEQUENTIAL', 'DIRECT', 'APPEND' |
| FORM | 'FORMATTED', 'UNFORMATTED' |
| RECL | record length (integer) |
| BLANK | 'NULL', 'ZERO' |
| POSITION | 'REWIND', 'APPEND', 'ASIS' |
| ACTION | 'READ', 'WRITE', 'READWRITE' |
| DELIM | 'APOSTROPHE', 'QUOTE', 'NONE' |
| PAD | 'YES', 'NO' |

## 2. CLOSE Statement
```fortran
CLOSE(UNIT=10, STATUS='DELETE')
```

## 3. INQUIRE Statement
```fortran
INQUIRE(FILE='data.txt', EXIST=exists, SIZE=fsize)
INQUIRE(UNIT=10, OPENED=isopen, NAME=fname)
```

## 4. REWIND / BACKSPACE / ENDFILE
```fortran
REWIND 10
BACKSPACE 10
ENDFILE 10
```

## 5. Code Generation

```cpp
f2c::file* fp = f2c::fopen("data.txt", "r");  // OPEN
f2c::fclose(fp, "KEEP");                        // CLOSE
f2c::inquire_file("data.txt", &exists, &fsize); // INQUIRE
```

## 6. Edge Cases

### STATUS='SCRATCH'
Temporary file, deleted on CLOSE. Implementation uses `tmpfile()` or unique temp name.

### RECL for Unformatted Direct Access
Record length in bytes (ifort) vs words (gfortran). Runtime macro `F2C_COMPILER_IS_IFORT`
handles the difference.

### OPEN as Variable Name
`OPEN` used as array name: parser disambiguates via context.
