# gap_mixed_deferred_char_result_variant

Discriminating variant test for `gap_mixed_deferred_char_result`, defeating
proxy fixes:

1. **Native Fortran caller -> converted C++ callee (`cpp_format_tag`)**:
   Exercises callee-side `ResultKind.DESCRIPTOR` lowering and
   `f2c::alloc_char_result_scope`, including non-empty strings, zero-length
   allocated `''` (`allocated == .true., len == 0`), early `RETURN`, and
   re-assignment into an already-allocated `ifort` `lhs` descriptor. Defeats
   caller-only proxy fixes.
2. **Visible `CHARACTER(LEN=*)` dummy + deferred-length result**:
   Both C++ -> native (`native_format_tag`) and native -> C++
   (`cpp_format_tag`) combine an assumed-length `CHARACTER` dummy with a
   `CHARACTER(LEN=:), ALLOCATABLE` result. Defeats wrong hidden-length
   parameter ordering or 4-byte `f2c_i4*` vs 8-byte `f2c_len_t*` stack
   corruption under `-i4`.
3. **Polymorphic TBP dynamic dispatch + `INTERFACE` external + proc pointer**:
   Converted C++ calls an overridable `class(base_msg_t), allocatable`
   binding, an explicit-`INTERFACE` external function `ext_describe`, and a
   `procedure(ext_describe), pointer` indirect call. Defeats proxies limited
   to direct module calls.
