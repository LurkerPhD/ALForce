# WHERE Construct — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 1 spec

## 1. Overview

```fortran
WHERE (A > 0)
  B = SQRT(A)
ELSEWHERE
  B = 0.0
END WHERE
```

## 2. Code Generation

```cpp
for (int i = 0; i < n; ++i) {
    if (a[i] > 0) b[i] = std::sqrt(a[i]);
    else b[i] = 0.0f;
}
```

WHERE is element-wise masked array assignment. ALForce generates loop with if-statement.
