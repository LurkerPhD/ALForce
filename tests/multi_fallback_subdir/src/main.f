c     multi_fallback_subdir — cross-subdir calls with fallback header
c
c     Tests:
c       1. Cross-file call discovery across subdirs (src/ → lib/)
c       2. Fallback .h generation for unparseable files
c       3. Converted C++ can include fallback .h and call through ABI
c
c     Layout:
c       src/main.f   — PROGRAM, calls calc_sub() [in lib/] and broken_sub() [in lib/]
c       lib/calc.f   — contains calc_sub() — parse OK
c       lib/broken.f — contains broken_sub() — parse FAIL (deliberate syntax error)
c
c     Expected:
c       lib/broken.f → broken.h (fallback with extern "C" declaration)
c       lib/calc.f   → calc.cpp + calc.h
c       src/main.f   → main.cpp (includes broken.h via cross-file resolution)
      program main
      call calc_sub()
      call broken_sub()
      write(6, '(a)') 'multi_fallback_subdir done'
      end
