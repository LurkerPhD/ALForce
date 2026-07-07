# CHARACTER Pointer/Pointee — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Cray Pointer to Character

```fortran
POINTER (P, C)
CHARACTER*8 C           ! pointee
P = LOC(BUFFER)          ! point to buffer
C = 'HELLO'              ! modifies buffer
```

## 2. Code Generation

```cpp
char* p;
f2c::fstring_ref<8> c(p);  // c references *p as 8-char string
```
