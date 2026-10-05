c     lib/broken.f — INTENTIONALLY BROKEN (unbalanced parenthesis)
c     This file CANNOT be parsed by ALForce.
c     The pipeline should generate a fallback broken.h with
c     extern "C" void F2C_ABI_PROC(broken_sub)(void);
      subroutine broken_sub()
      x = (1 + (2 - 3) * (
      print *, 'broken_sub: should not compile'
      end
