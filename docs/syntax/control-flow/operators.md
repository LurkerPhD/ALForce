# Dot Operators — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 2 specs

## 1. Overview

| Fortran | C++ | Notes |
|---------|-----|-------|
| `.EQ.` / `==` | `==` | |
| `.NE.` / `/=` | `!=` | |
| `.LT.` / `<` | `<` | |
| `.LE.` / `<=` | `<=` | |
| `.GT.` / `>` | `>` | |
| `.GE.` / `>=` | `>=` | |
| `.AND.` | `&&` | |
| `.OR.` | `||` | |
| `.NOT.` | `!` | |
| `.EQV.` | `==` | Logical equivalence |
| `.NEQV.` | `!=` | Logical non-equivalence |
| `.XOR.` | `^` | Extension |

## 2. Lexer Notes

**Bug**: Dot operators with spaces (`A . EQ. B`) — lexer must recognize
`  .[A-Z]` pattern as operator start.

`.NOT.` as prefix: handled via unary operator transformation in parser.
