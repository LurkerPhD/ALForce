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
// deepf2c targets (production and test builds).  F2C_ABI_CHAR_LEN_SYM maps
// the generated identifier to that symbol via an asm label; every body
// reference to the same identifier then resolves to it as well.  ifort
// emits a single module symbol, so no asm label is needed there.
#ifdef F2C_ABI_GFORTRAN
  #define F2C_ABI_CHAR_LEN_SYM(mod, name) \
      F2C_ABI_MODULE(mod, name) __asm__("_F." #mod "_MOD_" #name)
#else
  #define F2C_ABI_CHAR_LEN_SYM(mod, name) F2C_ABI_MODULE(mod, name)
#endif

