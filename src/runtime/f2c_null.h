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

// ── The SLOT a NULL() actual hands to a POINTER/ALLOCATABLE dummy ──
//
// F2018 15.5.2.12's absence rule ("a null pointer / unassociated actual
// makes the dummy not present") is written for a dummy that is NEITHER
// POINTER NOR ALLOCATABLE.  For one that is, the dummy is PRESENT whenever
// an actual was supplied — the association state of that actual is the
// dummy's own state, not its presence — so ``call pp(null())`` reaches a
// callee whose ``present(a)`` is TRUE and whose ``a`` is disassociated.
//
// A null SLOT cannot say that: ``present_`` reads the slot, so null means
// absent.  The reference compiler passes the ADDRESS OF A NULL OBJECT
// instead (gfortran ``-fdump-tree-original``: ``pp (&C.4693)`` beside
// ``static void * C.4693 = 0;``), which is exactly this.
//
// The object is typed by the DUMMY's descriptor type, because that is what
// the callee's ABI block casts the slot to; value-initialization is the
// disassociated state for every descriptor in this runtime.
template <typename D>
inline void* null_descriptor_slot() {
    static const D _absent{};
    return const_cast<void*>(static_cast<const void*>(&_absent));
}

} // namespace f2c
