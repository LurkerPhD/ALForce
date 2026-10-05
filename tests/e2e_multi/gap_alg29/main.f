C gap_alg29 — COMMON weak storage accumulates per C++ unit, .bss > 2GB
C Extracted from: benchmarks/NASTRAN-95/source/mis/alg29.f (stem alg29, BUILD_FAIL)
C
C Original trigger: converting mis/alg29.f to C++ was the 36th converted
C stem.  Every alforce-generated .cpp #includes common_blocks.h, which
C declares each COMMON block as __attribute__((weak)) char xxx_[N]
C storage.  GNU ld does NOT merge weak-definition storage: each .o that
C includes the header contributes its own copy to .bss.  NASTRAN's
C COMMON /zzzzzz/ (56 MB) therefore multiplied by the number of
C converted stems; with 35 C++ units .bss reached 2.094 GB (link OK),
C with 36 units it crossed 2^31 and gfortran link failed with:
C   relocation truncated to fit: R_X86_64_PC32 against symbol `condas_'
C   defined in COMMON section ...
C
C alg29.f itself is a clean arithmetic subroutine (no COMMON) — it was
C simply the last straw.  This test reproduces the accumulation with
C the minimal setup:
C   - fill1.f/fill2.f (converted to C++) declare COMMON /ZZZZZZ/ as a
C     1.2 GB DOUBLE PRECISION array → two 1.2 GB weak copies in .bss
C   - main.f (kept Fortran) declares COMMON /SMALL/ → its .comm symbol
C     is placed at the END of .bss (ld places COMMON symbols by size,
C     large first), i.e. beyond 2^31
C   - fill1.cpp/fill2.cpp reference small_ via PC32 → relocation
C     truncated to fit, exactly like condas_/unpakx_/packx_ in NASTRAN
C Fortran-only link: .comm symbols merge (one 1.2 GB + one 8 B) → OK.
C
C Repro: convert fill1.f+fill2.f to C++ (f2c_convert.txt), link with
C main.f via gfortran — link fails with "relocation truncated to fit".
      PROGRAM GAP_ALG29
      COMMON /SMALL/ S(2)
      INTEGER S
      CALL FILL1(7)
      CALL FILL2(9)
      END
