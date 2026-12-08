# gap_mixed_intent_out_allocatable_variant

Discriminating variant test for `gap_mixed_intent_out_allocatable`, defeating
proxy fixes:

1. **Argument evaluation order (`check_eval_order`)**:
   Passes `(allocated(arr), size(arr), arr, allocated(arr), 4, ok)`.
   F2018 9.7.3.2 requires all actual argument expressions to be evaluated
   before deallocating the `ALLOCATABLE, INTENT(OUT)` dummy. Defeats any
   naive pre-call `arr.deallocate()` emitted before argument evaluation.
2. **`POINTER, INTENT(OUT)` must NOT be deallocated (`rebind_ptr_out`)**:
   Passes a `POINTER` array to a `POINTER, INTENT(OUT)` dummy and verifies
   the target remains intact. Defeats conflating `ALLOCATABLE` and `POINTER`
   via `dummy_is_alloc_or_ptr`.
3. **`OPTIONAL` + `ALLOCATABLE, INTENT(OUT)` forwarding (`opt_alloc_out`)**:
   Tests both present-allocated forwarding and absent optional forwarding.
   Defeats proxies that ignore `OPTIONAL_FORWARD` or crash on null optional.
4. **Polymorphic dynamic dispatch (`obj%fill_out`)**:
   Calls a type-bound procedure on `class(base_t), allocatable :: obj`,
   which lowers to `CppIndirectCall` rather than `f2c::abi_call`. Defeats
   proxies that only handle `f2c::abi_call`.
5. **Explicit `INTERFACE` external procedure (`ext_alloc_out`)**:
   Calls a non-module native Fortran subroutine via an explicit `INTERFACE`
   block with `allocatable, intent(out)`. Defeats proxies that drop `INTENT`
   when `formal is None`.
