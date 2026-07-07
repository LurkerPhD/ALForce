# F90 General Features — Implementation Deep Dive

> Parent: [`index.md`](../index.md)

## 1. Free-Format Source
Detected by `.f90` / `.F90` extension. Lines can start in column 1.

## 2. IMPLICIT NONE
Mandatory explicit typing. Semantic pass enforces.

## 3. INTENT Attribute
`INTENT(IN)`, `INTENT(OUT)`, `INTENT(INOUT)` — documentation only,
no runtime effect in generated C++.

## 4. Attributes on Declarations
```fortran
REAL, DIMENSION(10), PARAMETER :: X = 1.0
```
Comma-separated attribute list parsed into Declaration node attributes.

## 5. :: Notation
Optional `::` in declarations — parsed as separator token.

## 6. INTENT
INTENT restrictions not enforced at runtime. Trusts programmer.
