# CHARACTER Argument Passing — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Hidden Length Argument

```fortran
CALL SUB(CH)        ! CHARACTER*8 CH
```
```cpp
sub_(ch, 8);         // hidden trailing length argument
```

## 2. ASSUMED-LENGTH (*)
```fortran
SUBROUTINE SUB(CH)
CHARACTER*(*) CH       ! length from caller
```
```cpp
void sub(char* ch, f2c_integer ch_len);
```

## 3. CHARACTER*N Function Return
```fortran
CHARACTER*8 FUNCTION F(X)
```
Function returns string via hidden first argument:
```cpp
void f(char* ret, f2c_integer ret_len, f2c_real* x);
```
