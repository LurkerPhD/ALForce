# GOTO / Labels — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 5 specs

## 1. Overview

```fortran
GOTO 100
ASSIGN 100 TO L       ! assigned GOTO
GOTO L, (100, 200, 300)  ! computed GOTO
```

## 2. Parser

### Labels
Numeric labels (1-99999) in columns 1-5 of fixed-format.
Recognized as statement labels.

### ASSIGN
`ASSIGN label TO var` → var holds label value.

### Computed GOTO
`GOTO (l1, l2, ...), index` → branch to label at position `index`.

### Assigned GOTO
`GOTO var` or `GOTO var, (l1, l2, ...)` → branch to label stored in `var`.

## 3. Code Generation

### Direct GOTO
```cpp
goto label_100;
```

### Computed GOTO
```cpp
switch (index - 1) {
    case 0: goto label_100;
    case 1: goto label_200;
    default: goto label_300;
}
```

### Assigned GOTO
```cpp
// var holds a label pointer (void*)
goto *(void*)label_var;
```

## 4. Edge Cases

### Label Scope
Labels are local to a subprogram. Cross-file GOTO impossible.

### Label on FORMAT
`100 FORMAT(...)` — label can be both a FORMAT label and a GOTO target.
