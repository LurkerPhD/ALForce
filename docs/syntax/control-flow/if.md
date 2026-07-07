# IF Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 6 specs

## 1. Overview

### Logical IF
```fortran
IF (X .GT. 0.0) Y = SQRT(X)
```

### Block IF-ELSE-ENDIF
```fortran
IF (X .GT. 0.0) THEN
  Y = SQRT(X)
ELSE IF (X .LT. 0.0) THEN
  Y = 0.0
ELSE
  Y = 0.0
END IF
```

### Arithmetic IF
```fortran
IF (X) 100, 200, 300   ! → GOTO based on sign: <0, =0, >0
```

## 2. Parser
- Logical IF: `IF (expr) statement` (no THEN, single statement)
- Block IF: `IF (expr) THEN` ... `END IF`
- Arithmetic IF: `IF (expr) label, label, label`

## 3. Code Generation

### Logical IF
```cpp
if (x > 0.0f) y = std::sqrt(x);
```

### Block IF
```cpp
if (x > 0.0f) {
    ...
} else if (x < 0.0f) {
    ...
} else {
    ...
}
```

### Arithmetic IF
```cpp
f2c_real _tmp = x;
if (_tmp < 0) goto label_100;
else if (_tmp == 0) goto label_200;
else goto label_300;
```

## 4. Edge Cases

### .NOT. at Start of IF
`IF (.NOT. condition) ...` — parser must handle dot operator without
confusing with Fortran `.NOT.` operator.

### Dot Operators with Spaces
`IF (A .EQ. B)` — correctly parsed even with spaces around dots.
