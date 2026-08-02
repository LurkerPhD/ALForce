C gap_common_implied_do.f
C Source: NASTRAN/mis/alg11.f (line ~961)
C Pattern: WRITE with implied DO using a COMMON variable as loop variable
C          generates f2c::ido_ref() with common_ref<T>, whose for_each()
C          tries static_cast<common_ref<int>>(int_literal) which fails.
C ifort:     OK
C deepf2c:   FAIL (build: no matching function common_ref<int>::common_ref(const int&))
      PROGRAM CMMN_IDO
      COMMON /BLOCK/ I, J
      I = 0
      J = 0
      WRITE(*,*) (I, I=1,5)
      END
