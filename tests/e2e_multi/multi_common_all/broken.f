c     broken.f — INTENTIONALLY BROKEN (unbalanced parens)
c     Declares COMMON /data/ with 4 variables — the LONGEST layout.
c     DeepF2C cannot parse this file, but common_blocks.cpp should
c     STILL include the /data/ COMMON block (from regex scan).
c     The buffer size should be 32 bytes (4 × 8 under --int8 --real8).
      subroutine broken_extra()
      common /data/ p, q, r, s
      integer p, q
      real r, s
      p = (1 + (2
      end
