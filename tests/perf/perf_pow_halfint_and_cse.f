C PERF_REPRO: half-integer powers (r**0.5d0, r**(-1.5d0)) + repeated
C runtime-exponent (r0/r)**alp CSE (TBLite s-dftd3/partition
C get_atm_dispersion_derivs ATM damping loop).
C
C Mechanism: std::pow lacks GCC's pure/const attribute under default
C -fmath-errno, blocking CSE of identical (r0/r)**alp calls, and literal
C half-integer powers like r**0.5d0 / r**(-1.5d0) called libm pow()
C instead of sqrt + mul/div.
      MODULE M_POW_ATM
      IMPLICIT NONE
      CONTAINS
      DOUBLE PRECISION FUNCTION ATM_KERNEL(N, ALP, R0) RESULT(ACC)
      INTEGER, INTENT(IN) :: N
      DOUBLE PRECISION, INTENT(IN) :: ALP, R0
      INTEGER :: I
      DOUBLE PRECISION :: R1, R2, R3, FDMP, DF, T1, T2, S

      ACC = 0.0D0
      DO I = 1, N
        R1 = 0.5D0 + DBLE(MOD(I, 997)) * 0.01D0
        R2 = 0.7D0 + DBLE(MOD(I, 991)) * 0.01D0
        R3 = 0.9D0 + DBLE(MOD(I, 983)) * 0.01D0
        S = (R1 ** 0.5D0) + (R2 ** 0.5D0) + (R3 ** 0.5D0)
        T1 = (R0 / R1) ** ALP
        FDMP = 1.0D0 / (1.0D0 + 6.0D0 * T1)
        T2 = (R0 / R1) ** ALP
        DF = -6.0D0 * ALP * T2 * FDMP * FDMP
        ACC = ACC + S * FDMP + DF * (R1 ** (-1.5D0))
      END DO
      END FUNCTION ATM_KERNEL
      END MODULE M_POW_ATM

      PROGRAM PERF_POW_HALFINT_AND_CSE
      USE M_POW_ATM
      IMPLICIT NONE
      DOUBLE PRECISION :: ALP, RES
      ALP = 16.0D0 / 3.0D0
      RES = ATM_KERNEL(3000000, ALP, 2.5D0)
      PRINT '(ES20.12)', RES
      END PROGRAM PERF_POW_HALFINT_AND_CSE
