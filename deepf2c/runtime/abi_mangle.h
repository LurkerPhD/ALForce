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
