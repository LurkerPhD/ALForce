# CHARACTER Intrinsics — Implementation Deep Dive

> Parent: [`general.md`](general.md)

| Fortran | C++ | Notes |
|---------|-----|-------|
| `LEN(C)` | `c_len` or `sizeof(c)` | String length |
| `INDEX(S, SUB)` | `f2c::index(s, sub)` | Substring position |
| `LGE(A, B)` | `std::string::compare >= 0` | Lexical >= |
| `LGT(A, B)` | `std::string::compare > 0` | Lexical > |
| `LLE(A, B)` | `std::string::compare <= 0` | Lexical <= |
| `LLT(A, B)` | `std::string::compare < 0` | Lexical < |
| `ICHAR(C)` | `static_cast<int>(c[0])` | Char→int |
| `CHAR(I)` | `static_cast<char>(i)` | Int→char |
| `TRIM(C)` | `f2c::trim(c)` | Remove trailing spaces |
| `ADJUSTL(C)` | `f2c::adjustl(c)` | Left-adjust |
| `ADJUSTR(C)` | `f2c::adjustr(c)` | Right-adjust |
| `REPEAT(C, N)` | `f2c::repeat(c, n)` | Repeat N times |
| `SCAN(C, SET)` | `f2c::scan(c, set)` | Find any char |
| `VERIFY(C, SET)` | `f2c::verify(c, set)` | Find char NOT in set |
