# Control Flow Miscellaneous — Implementation Deep Dive

> Parent: [`index.md`](../index.md)

## 1. CONTINUE
```fortran
100 CONTINUE    ! no-op, used as label target
```
→
```cpp
label_100: ;   // empty statement with label
```

## 2. STOP
```fortran
STOP
STOP 'message'
```
→
```cpp
std::exit(0);
f2c::stop("message");
```

## 3. PAUSE
```fortran
PAUSE
PAUSE 'prompt'
```
→ Interactive prompt (debugging). Runtime calls `f2c::pause()`.

## 4. RETURN
```fortran
RETURN          ! normal return from subprogram
```
→ `return;` or `return ret_value;` for functions.

## 5. Keyword Shadowing
Variables named `IF`, `DO`, `CASE`, etc. — parser disambiguates by context.
