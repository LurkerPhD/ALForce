# fstring Default Initialization and RAW Byte Output

## fstring Default Constructor

In Fortran, CHARACTER variables on the stack are NOT initialized by the compiler.
gfortran leaves them with whatever content was on the stack (typically zeroes).

The C++ `fstring<N>` default constructor now zero-initializes (`std::memset(data_, 0, N)`)
to match gfortran's runtime behavior, rather than space-initializing.

## CHARACTER RAW Byte Output

Fortran list-directed output for CHARACTER values outputs all N bytes of the variable,
including null bytes. The `write_default_fp` and `write_default_nospace_fp` functions
in `runtime/write.h` use `fwrite()` instead of `fprintf("%.*s")` to ensure null bytes
are written to stdout without being interpreted as string terminators by printf.
