// ═══════════════════════════════════════════════════════════════
// alforce runtime — native-Fortran CLASS descriptor (polymorphic dummy)
//
//   Fortran:  class(t), intent(inout) :: self
//   C++      : f2c::class_desc<t>* self   (crossed by ADDRESS)
//
// A dummy declared ``class(t)`` is POLYMORPHIC, and every supported
// native compiler passes such a dummy as a two-word descriptor rather than
// as the object's address:
//
//     struct { T* data; void* type_info; }
//
// The callee reaches the object through the FIRST word.  A caller that
// instead hands over the data pointer itself is faithfully sending the
// object's address where the callee reads a descriptor — the callee then
// treats the object's first bytes as the descriptor's ``data`` field and
// dereferences them (measured: gfortran SIGSEGVs, ifort's
// ``class(t)::self`` body stores through the garbage pointer).
//
// The layout is not a guess and not compiler-specific in its first two
// words: disassembling a native caller of ``class(t)::self`` on this
// machine shows both gfortran and ifort building ``{ .data = &obj,
// .type_info = <vtbl/dyntype> }`` and invoking the callee with the
// descriptor's ADDRESS, and both callees read ``data`` from offset 0 and
// ``type_info`` from offset 8 — the same two words in the same order.
//
// ``type_info`` is left null: an unrecognised polymorphic dummy is used for
// its declared type in every shape alforce lowers (the corpora declare no
// EXTENDS and no CLASS(*) ), so no intrinsic type check can observe it, and
// a compiler's own vtable symbol is not something a source translator can
// name.  A callee that performs a dynamic type check is a later feature.
//
// This is the SCALAR analogue of ``f2c::fortran_array``: a descriptor view
// whose whole value is what the native side defines, so it crosses the ABI
// by address (``is_abi_descriptor``).
// ═══════════════════════════════════════════════════════════════
#pragma once

namespace f2c {

template<typename T>
struct class_desc {
    T* data;        // the object the passed-object dummy is bound to
    void* type_info;  // dynamic type; null (see the header comment)
};

// Wrap an object the caller already owns as the passed-object argument of a
// ``class(t)`` dummy.  Deduced from the object, so the generated call site
// reads ``f2c::make_class_desc(c)`` and never names the type itself.
template<typename T>
inline class_desc<T> make_class_desc(T& obj) {
    return class_desc<T>{&obj, nullptr};
}

// ``class_desc`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines for a polymorphic dummy, so it must cross the
// ABI by ADDRESS — ``f2c_arg`` hands over ``&desc`` (a temporary whose
// lifetime is the full call expression), never the ``data`` field.
template <typename T>
struct is_abi_descriptor<class_desc<T>> : std::true_type {};

} // namespace f2c
