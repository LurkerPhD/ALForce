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
// ── gfortran (GCC Fortran) ──────────────────────────────────────────
//   subroutine foo       → symbol "foo_"       (lowercase + underscore)
//   module bar's subroutine foo → symbol "__bar_MOD_foo"
#ifdef F2C_ABI_GFORTRAN
  #define F2C_ABI_PROC(name)         name ## _
  #define F2C_ABI_MODULE(mod, name)  __ ## mod ## _MOD_ ## name
#endif

// ── ifort / ifx (Intel Fortran) ─────────────────────────────────────
//   subroutine foo             → symbol "foo_" or "FOO"
//   module bar's subroutine foo → symbol "bar_mp_foo_"
#ifdef F2C_ABI_IFORT
  #define F2C_ABI_PROC(name)         name ## _
  #define F2C_ABI_MODULE(mod, name)  mod ## _mp_ ## name ## _
#endif

// ── Default: gfortran convention ────────────────────────────────────
#ifndef F2C_ABI_PROC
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
// linker symbol, so the value that crosses is the closure OBJECT's own
// address: a lambda with no capture-default publishes it through the
// function-pointer conversion performed here.  The conversion is spelled
// once, in the runtime, so no lowering site decides C++ syntax.
//
// A closure that captures has no such conversion (measured against g++ for
// both an empty and a non-empty capture list), which matches the Fortran
// rule: with a static chain required, the ABI has nowhere to carry it.
//
// The whole header is deliberately guard-free — every other definition in it
// is a macro, which re-defining is harmless — so this one non-macro
// definition carries its own guard rather than changing the header's
// inclusion semantics for all the macro users.
#ifndef F2C_PROC_ADDRESS_DEFINED
#define F2C_PROC_ADDRESS_DEFINED
namespace f2c {
template<typename F>
inline void* proc_address(F fn) {
    return reinterpret_cast<void*>(+fn);
}
}   // namespace f2c
#endif
