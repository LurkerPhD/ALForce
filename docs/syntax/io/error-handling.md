# I/O Error Handling — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: I/O error specs

## 1. ERR= and IOSTAT=

```fortran
READ(5, *, IOSTAT=ios, ERR=999) X
WRITE(6, *, IOSTAT=ios, ERR=999) X
```

## 2. Code Generation
```cpp
f2c_integer ios;
if ((ios = f2c::read(5, &x)) != 0) goto label_999;
```

## 3. END=

```fortran
READ(5, *, END=999) X
```
→
```cpp
if (f2c::read(5).is_eof()) goto label_999;
```

## 4. IOSTAT Values
- 0: Success
- Negative: EOF
- Positive: Error
