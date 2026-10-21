// ═══════════════════════════════════════════════════════════════
// alforce runtime — the NULL() sentinel (F2018 16.9.141)
//
// ``NULL()`` / ``NULL(MOLD)`` denotes a DISASSOCIATED pointer.  Its only
// observable behaviour depends on the context it is written in:
//
//   * as an ARGUMENT it crosses the ABI as a null pointer (see
//     ``f2c_arg``/``descriptor_object`` in common.h — an unmarshalled
//     descriptor has no object to pass by address);
//   * as the right-hand side of a POINTER ASSIGNMENT it must leave the
//     TARGET's own representation disassociated — a raw ``T*`` becomes
//     nullptr, an owning descriptor (``f2c::scalar_ptr``) clears the pointer
//     it holds.
//
// The sentinel is therefore a TYPE the pointer containers can be constructed
// from and assigned, and it converts to a null pointer of any pointee type so
// a raw pointer target needs no special case.  This header exists so both
// common.h (the ABI helpers) and the pointer containers can name it without
// one of them having to be included after the other.
// ═══════════════════════════════════════════════════════════════
#pragma once

namespace f2c {

struct null_ptr_t {
    // ``p => NULL()``: the target decides how a disassociated pointer is
    // spelled, so the sentinel offers itself as a null pointer of the
    // pointee type and lets the target's own pointer-assignment rule answer.
    template<typename T> operator T*() const { return nullptr; }
    // LEN of a disassociated CHARACTER pointer: it denotes no characters, so
    // the length the Fortran ABI's hidden slot carries is 0.  A deferred
    // length is asked of the ACTUAL at run time (``.len()``), and a NULL
    // actual must answer the same question every other actual does
    // (gap_dg_null_actual_2: ``call s(null(d))`` emitted
    // ``f2c::null_ptr().len()``).
    int len() const { return 0; }
};

inline null_ptr_t null_ptr() { return {}; }

} // namespace f2c
