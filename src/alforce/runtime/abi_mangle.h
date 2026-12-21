#pragma once

// ── ABI Name Mangling for Fortran/C++ Interoperability ──────────────
//
// Fortran compilers mangle procedure names at the linker-symbol level.
// This header defines macros that generate linker symbols matching the
// target Fortran compiler's convention, enabling ABI-level compatibility
// between Fortran and generated C++ object files.
//
// Usage:
//   extern "C" void F2C_ABI_PROC(myproc)(void*);         // non-module
//   extern "C" void F2C_ABI_MODULE(mymod, myproc)(void*); // module-contained
//
// Selection: the transpiler (-D flag) or build system selects one set.
// Default is gfortran.
//
#if defined(F2C_ABI_GFORTRAN) && defined(F2C_ABI_IFORT)
  #error "F2C_ABI_GFORTRAN and F2C_ABI_IFORT cannot both be defined"
#endif

// Derive F2C_FC_* when callers define only F2C_ABI_*.
#if defined(F2C_ABI_GFORTRAN) && !defined(F2C_FC_GFORTRAN)
  #define F2C_FC_GFORTRAN 1
#elif defined(F2C_ABI_IFORT) && !defined(F2C_FC_IFORT)
  #define F2C_FC_IFORT 1
#endif

// ── gfortran (GCC Fortran) ──────────────────────────────────────────
//   subroutine foo       → symbol "foo_"       (lowercase + underscore)
//   module bar's subroutine foo → symbol "__bar_MOD_foo"
#ifdef F2C_ABI_IFORT
  #define F2C_ABI_PROC(name)         name ## _
  #define F2C_ABI_MODULE(mod, name)  mod ## _mp_ ## name ## _
#elif defined(F2C_ABI_GFORTRAN)
  #define F2C_ABI_PROC(name)         name ## _
  #define F2C_ABI_MODULE(mod, name)  __ ## mod ## _MOD_ ## name
#else
  #define F2C_ABI_PROC(name)         name ## _
  #define F2C_ABI_MODULE(mod, name)  __ ## mod ## _MOD_ ## name
#endif

// ── Deferred-length ALLOCATABLE CHARACTER module variable ──────────
// gfortran emits a module's CHARACTER(LEN=:), ALLOCATABLE variable as TWO
// independent linker symbols: __<mod>_MOD_<name> (the data field) and
// _F.<mod>_MOD_<name> (the hidden length field).  Their relative addresses
// flip with the optimization level (-O0 vs -O1+; verified against gfortran
// 13.3), so the C++ descriptor view (f2c::fortran_char) must anchor on the
// _F. symbol, which is the 16-byte region base in -O1+ builds — the layout
// alforce targets (production and test builds).  F2C_ABI_CHAR_LEN_SYM maps
// the generated identifier to that symbol via an asm label; every body
// reference to the same identifier then resolves to it as well.  ifort
// emits a single module symbol, so no asm label is needed there.
#ifdef F2C_ABI_GFORTRAN
  #define F2C_ABI_CHAR_LEN_SYM(mod, name) \
      F2C_ABI_MODULE(mod, name) __asm__("_F." #mod "_MOD_" #name)
#else
  #define F2C_ABI_CHAR_LEN_SYM(mod, name) F2C_ABI_MODULE(mod, name)
#endif

// ── Deferred-length ALLOCATABLE CHARACTER scalar function result ABI ──
// gfortran passes two leading pointers: (char** pstr, size_t* plen).
// ifort passes one leading pointer to a 48-byte rank-0 Intel descriptor.
#ifdef F2C_ABI_IFORT
  #define F2C_ABI_ALLOC_CHAR_RES_PARAMS(pstr, plen) void* pstr
  #define F2C_ABI_ALLOC_CHAR_RES_ARGS(pstr, plen)   (pstr)
  #define F2C_ABI_ALLOC_CHAR_RES_TYPES              void*
#else
  #define F2C_ABI_ALLOC_CHAR_RES_PARAMS(pstr, plen) void* pstr, f2c::f2c_len_t* plen
  #define F2C_ABI_ALLOC_CHAR_RES_ARGS(pstr, plen)   (pstr), (plen)
  #define F2C_ABI_ALLOC_CHAR_RES_TYPES              void*, f2c::f2c_len_t*
#endif

// ── Deferred-length ALLOCATABLE CHARACTER scalar dummy argument ABI ──
// gfortran passes a void* char** slot at the dummy position and a trailing
// hidden f2c::f2c_len_t* length-pointer slot after all explicit parameters.
// ifort passes one pointer to a 48-byte rank-0 Intel descriptor.
#ifdef F2C_ABI_IFORT
  #define F2C_ABI_ALLOC_CHAR_DUMMY_PARAMS(pstr, plen) void* pstr
  #define F2C_ABI_ALLOC_CHAR_DUMMY_TYPES              void*
  #define F2C_ABI_ALLOC_CHAR_DUMMY_ARGS(pstr, plen)   (pstr)
  #define F2C_ABI_ALLOC_CHAR_DUMMY_ARG(obj)           ((obj).abi_desc())
  #define F2C_ABI_ALLOC_CHAR_DUMMY_PTR_ARG(obj)       ((obj).abi_desc())
  #define F2C_ABI_ALLOC_CHAR_DUMMY_LEN_TYPE_TAIL
#else
  #define F2C_ABI_ALLOC_CHAR_DUMMY_PARAMS(pstr, plen) void* pstr, f2c::f2c_len_t* plen
  #define F2C_ABI_ALLOC_CHAR_DUMMY_TYPES              void*, f2c::f2c_len_t*
  #define F2C_ABI_ALLOC_CHAR_DUMMY_ARGS(pstr, plen)   (pstr), (plen)
  #define F2C_ABI_ALLOC_CHAR_DUMMY_ARG(obj)           ((obj).abi_pstr()), ((obj).abi_plen())
  #define F2C_ABI_ALLOC_CHAR_DUMMY_PTR_ARG(obj)       ((obj).abi_pstr())
  #define F2C_ABI_ALLOC_CHAR_DUMMY_LEN_TYPE_TAIL      , f2c::f2c_len_t*
#endif

// ── Canonical LOGICAL .TRUE. representation ────────────────────────
// What a Fortran compiler stores for .TRUE. differs per target, and the
// difference is observable rather than cosmetic: it is what a LOGICAL
// travels as through the void* ABI and what an assignment of LOGICAL to
// INTEGER yields (a widespread extension).  Measured on this machine:
//
//   gfortran 13.3 : .TRUE. = 0x00000001 / 0x0000000000000001
//   ifort 2021.4  : .TRUE. = 0xFFFFFFFF / 0xFFFFFFFFFFFFFFFF
//
// Both agree .FALSE. = 0, and both test the truth of a LOGICAL as
// "storage is non-zero".  So the two never disagree about a BRANCH — but
// they do disagree about the stored pattern, which is why f2c_l4/f2c_l8
// must produce THIS value from their &&, || and ! (and F2C_TRUE4/F2C_TRUE8
// must BE it): a .TRUE. built by an operator and a .TRUE. written as a
// literal have to be the same object, or comparing them (Fortran .EQV.)
// is wrong.  Getting this from the ABI layer rather than hardcoding one
// target's value is the point: the same generated C++ is correct for both.
//
// The #else is gfortran, matching the F2C_ABI_PROC default above.  Every
// generated translation unit defines one of the two macros (the emitter
// writes them ahead of this include); the default only serves standalone
// runtime probes compiled natively.
#ifdef F2C_ABI_IFORT
  #define F2C_LOGICAL_TRUE_4  (-1)
  #define F2C_LOGICAL_TRUE_8  (-1LL)
#else
  #define F2C_LOGICAL_TRUE_4  (1)
  #define F2C_LOGICAL_TRUE_8  (1LL)
#endif

// ── Code address of a procedure the ABI carries as an opaque void* ──
// Fortran hands a procedure to a `procedure(iface)` dummy as a code
// address, which the ABI models as `void*` (see `src/abi/arg_classes.py`,
// classes `external_func` / `external_dummy` / `contained_proc`).  A
// CONTAINS (internal) procedure is lowered to a C++ lambda rather than to a
// linker symbol, so what crosses the ABI is an address that must invoke
// THAT closure.
//
// Taking the closure's own address cannot do it.  A lambda publishes one
// through its function-pointer conversion only when it captures nothing
// (measured against g++ for `[]`, `[&]` and `[=]`), and an internal
// procedure sees its host's locals by host association (F2018 19.5.4), so
// its body generally does capture.  `+fn` is therefore not the answer for a
// capturing closure, and the two properties Fortran requires of one entity
// -- "its code address can be handed out" and "it still sees its host's
// locals" -- must hold together instead of trading one for the other.
//
// A closure that captures nothing has no host state to bind, so it keeps the
// representation it always had: it IS its own code address.  What is added
// here is for the capturing case -- a BOUND code address: a per-signature
// stub that invokes the closure object the address was taken of.  The stub
// lives in `proc_detail::proc_stubs<Sig>` (one static table per distinct
// signature, sized `PROC_POOL_CAPACITY`); the closure it invokes is a slot of
// the process-wide binding table.  A signature's stub therefore has the exact
// type the ABI call site casts back to, and the entry takes the closure as
// its first argument -- the pointer the ABI calls it through carries no room
// for one, so the stub supplies it from the table.
//
// Slots are claimed per HOST ACTIVATION (a nested internal procedure's
// address is handed out inside its own activation, so its `obj` is a
// different object and needs a slot of its own): `f2c::proc_scope`, which
// the lowering places at the entry of every procedure that hands one out,
// restores the table's mark at exit.  The slots above the mark are then free
// again, so a repeated activation reuses the SAME stub address for the same
// closure -- which is what makes a procedure pointer's identity stable
// across calls -- and no address outlives the closure it names, even though
// a Fortran internal procedure may be invoked from outside its host while
// the host instance is active (F2018 NOTE 12.18).
//
// The whole header is deliberately guard-free — every other definition in it
// is a macro, which re-defining is harmless — so this one non-macro
// definition carries its own guard rather than changing the header's
// inclusion semantics for all the macro users.
#ifndef F2C_PROC_ADDRESS_DEFINED
#define F2C_PROC_ADDRESS_DEFINED
#include <array>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <type_traits>
#include <utility>

namespace f2c {
// The gfortran ABI passes nondeferred CHARACTER lengths by value as size_t.
using f2c_len_t = std::size_t;
namespace proc_detail {

// One bound closure: the object the address was taken of, the type-erased
// thunk that invokes it with its own signature, and the identity of that
// signature (a stub table's own address).  The signature is part of the
// binding's identity, not decoration: slots are shared by every signature,
// so a de-duplication that compared only `obj` could return one signature's
// stub for another signature's closure whose object happens to sit at the
// same address.
struct proc_binding {
    void* obj;
    void* invoke;
    const void* sig;
};

// How many bindings one activation may have live at once.  The bound is on
// NESTED hand-outs — an activation keeps its own bound addresses valid while
// it is live, so a host that hands out an internal procedure and then
// recurses holds one slot per level (a static trampoline table is a finite
// resource by construction; NAG Fortran manages a fixed-size trampoline
// stack the same way).  It is a macro so a program that nests more deeply
// can raise it at build time without editing this header; the error below
// names it.
#ifndef F2C_PROC_POOL_CAPACITY
#define F2C_PROC_POOL_CAPACITY 256
#endif
constexpr std::size_t PROC_POOL_CAPACITY =
    static_cast<std::size_t>(F2C_PROC_POOL_CAPACITY);

// The binding table outlives every activation; `proc_scope` only rewinds the
// mark, so the storage is not reallocated per call.
inline thread_local proc_binding proc_pool[PROC_POOL_CAPACITY] = {};
inline thread_local std::size_t proc_pool_mark = 0;

// The stub family of one signature: entry<I> is the code address handed out
// for table slot I, and `thunk<F>` is the type-erased invoker of a closure of
// type F with that signature.  `SigPtr` is a function POINTER type, so the
// partial specialisation recovers the argument and result types the stub
// must spell.
template <typename SigPtr>
struct proc_stubs;

template <typename R, typename... A>
struct proc_stubs<R (*)(A...)> {
    using sig_ptr = R (*)(A...);

    template <std::size_t I>
    static R entry(A... a) {
        const proc_binding& b = proc_pool[I];
        return reinterpret_cast<R (*)(void*, A...)>(b.invoke)(b.obj, a...);
    }

    template <std::size_t... Is>
    static constexpr std::array<sig_ptr, PROC_POOL_CAPACITY>
    build(std::index_sequence<Is...>) {
        return { &entry<Is>... };
    }

    static inline const std::array<sig_ptr, PROC_POOL_CAPACITY> stubs =
        build(std::make_index_sequence<PROC_POOL_CAPACITY>{});

    template <typename F>
    static void* thunk() {
        // The public entry takes the closure by reference and derives
        // `sig_ptr` from `F::operator()`, so `F` invokes with EXACTLY this
        // signature's argument and result types.  The thunk's body is what
        // makes the type-erased dispatch in `entry` sound: it is the only
        // place `F` meets this stub table.  Assert it where it is spelled,
        // rather than leaving the reinterpret_cast in `entry` to trust a
        // caller that is out of this file's sight.
        auto invoke = +[](void* o, A... a) -> R {
            return (*static_cast<F*>(o))(a...);
        };
        static_assert(
            std::is_same_v<decltype(invoke), R (*)(void*, A...)>,
            "proc_address: closure signature does not match its stub table");
        return reinterpret_cast<void*>(invoke);
    }
};

// The signature a closure invokes with, read off its call operator.
template <typename M>
struct signature_of;
template <typename R, typename C, typename... A>
struct signature_of<R (C::*)(A...) const> { using type = R (*)(A...); };
template <typename R, typename C, typename... A>
struct signature_of<R (C::*)(A...)> { using type = R (*)(A...); };

}   // namespace proc_detail

// An activation record for handed-out internal procedures.  Declared at the
// entry of a procedure that hands out an address; it rewinds the binding
// table at exit, releasing exactly the slots that activation claimed.
struct proc_scope {
    std::size_t saved = proc_detail::proc_pool_mark;
    proc_scope() = default;
    proc_scope(const proc_scope&) = delete;
    proc_scope& operator=(const proc_scope&) = delete;
    ~proc_scope() { proc_detail::proc_pool_mark = saved; }
};

template<typename F>
inline void* proc_address(F& fn) {
    using ptr = typename proc_detail::signature_of<
        decltype(&F::operator())>::type;
    if constexpr (std::is_convertible_v<F&, ptr>) {
        // A closure that captures nothing IS its own code address: it has no
        // host state to bind, so it needs no binding and no slot, and its
        // address is valid for as long as the program runs.  This is the
        // representation the ABI used before bound addresses existed, and it
        // remains the right one for exactly the closures it was right for.
        return reinterpret_cast<void*>(+fn);
    } else {
        using stubs = proc_detail::proc_stubs<ptr>;
        // The same closure handed out twice in one activation yields the
        // same address, so a procedure pointer that was associated and then
        // compared or re-associated keeps one target.  The signature table's
        // own address is matched too — one closure type can only ever
        // produce `stubs`, but a slot is shared by every signature, so
        // identity must cover both.
        for (std::size_t i = 0; i < proc_detail::proc_pool_mark; ++i)
            if (proc_detail::proc_pool[i].obj == static_cast<void*>(&fn)
                    && proc_detail::proc_pool[i].sig == &stubs::stubs)
                return reinterpret_cast<void*>(stubs::stubs[i]);
        if (proc_detail::proc_pool_mark == proc_detail::PROC_POOL_CAPACITY) {
            fprintf(stderr,
                    "[f2c] internal procedure address table exhausted "
                    "(%zu live bindings in one activation); rebuild with "
                    "-DF2C_PROC_POOL_CAPACITY=<larger>.\n",
                    proc_detail::PROC_POOL_CAPACITY);
            std::abort();
        }
        const std::size_t i = proc_detail::proc_pool_mark++;
        proc_detail::proc_pool[i].obj = static_cast<void*>(&fn);
        proc_detail::proc_pool[i].invoke = stubs::template thunk<F>();
        proc_detail::proc_pool[i].sig = &stubs::stubs;
        return reinterpret_cast<void*>(stubs::stubs[i]);
    }
}
}   // namespace f2c
#include "f2c_readability.h"
#endif
