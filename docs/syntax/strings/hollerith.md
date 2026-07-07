# Hollerith Constants — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Overview

```fortran
DATA T /4HSTAT/      ! 'STAT' stored as hollerith
CALL SUB(4HSTAT)     ! passed as argument
```

## 2. Parser
`nH<chars>` where n = exact character count.

## 3. Code Generation

Hollerith stored in INTEGER or REAL variable via bitwise copy (TRANSFER-like).
For CHARACTER targets: direct string copy.
