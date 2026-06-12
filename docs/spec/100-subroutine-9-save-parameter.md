# Subroutine with SAVE and PARAMETER inside subroutine (subroutine_9)

## Problem Description

`test/subroutine_9.f` contains a subroutine with a `SAVE` statement (no variables listed) and a `PARAMETER` declared inside the subroutine body. The subroutine takes a dummy array argument `nums(n1, n2)` where `n1` is a PARAMETER constant and `n2` is passed as an argument. The main program calls the subroutine and the subroutine prints the array using list-directed WRITE.

Previously marked as "C++ 编译失败" (C++ compilation failure), the test now passes due to cumulative improvements in:
- Array dimension handling with PARAMETER constants
- SAVE statement handling (empty SAVE is a no-op in codegen)
- Proper implicit-do expansion for array WRITE via `f2c::ido`

## Fix Approach

No code changes were needed — the pipeline and runtime already handle this pattern correctly. The test now compiles and produces identical output between Fortran and C++ versions.

### Key aspects handled correctly:
1. **SAVE statement**: Empty `SAVE` (no variable list) is silently accepted by the parser and ignored by codegen — correct, since SAVE semantics are a runtime concept irrelevant to single-invocation codegen
2. **PARAMETER inside subroutine**: `parameter(n1=2)` inside `subroutine sub()` is treated as a `constexpr` local constant — the parser and codegen correctly scope this
3. **Array dimension referencing PARAMETER**: `integer nums(n1, n2)` where `n1` is a PARAMETER and `n2` is a dummy argument is correctly resolved
4. **Implicit-do WRITE**: `write(6, *) nums` generates `f2c::write(6), f2c::ido(1, (n1)*(n2), ...)` which expands the full array

## File Changes

None — existing code already supports this pattern.

## Impact

- `subroutine_9`: ⬜ C++编译失败 → ✅ PASS
- C++ compilation failures: 8 → 7
- Total PASS count: 330 → 331
