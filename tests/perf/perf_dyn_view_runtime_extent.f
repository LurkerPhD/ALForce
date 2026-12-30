C PERF_REPRO: runtime-extent multi-dim f2c::view indexing (FFTPACK passf /
C NJOY2016 samm pattern).
C
C Mechanism: f2c::view<T>(_p, ido, ip, l1) returned heavy arr<T, N> subclass
C (alias_view) carrying std::vector/_owns/_step/_lb and 32-bit int _flat_off
C indexing (plus ambiguous multi-dim operator() via `using Base::operator();`).
C Lightweight POD dyn_view<T, R, OneBased> with alias_load/common_ref and
C 64-bit ptrdiff_t _flat_off matches gfortran stride arithmetic and enables
C full SRA on both g++ and clang++ while preserving C3 strict-aliasing safety.
C
C PERF_RATIO 1.15
      SUBROUTINE PASSF_DYN_KERN(IDO, IP, L1, IDL1, CC, CH, C2, CH2, WA)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: IDO, IP, L1, IDL1
      DOUBLE PRECISION, INTENT(IN) :: CC(IDO, IP, L1), WA(*)
      DOUBLE PRECISION, INTENT(INOUT) :: CH(IDO, L1, IP)
      DOUBLE PRECISION, INTENT(INOUT) :: C2(IDL1, IP), CH2(IDL1, IP)
      INTEGER :: I, J, JC, K, L, LC, IK, IPP2, IPPH, IDL, IDLJ, INC, IDP
      DOUBLE PRECISION :: WAR, WAI

      IPP2 = IP + 2
      IPPH = (IP + 1) / 2
      IDP = IP * IDO

      DO K = 1, L1
        DO J = 2, IPPH
          JC = IPP2 - J
          DO I = 1, IDO
            CH(I, K, J)  = CC(I, J, K) + CC(I, JC, K)
            CH(I, K, JC) = CC(I, J, K) - CC(I, JC, K)
          ENDDO
        ENDDO
        DO I = 1, IDO
          CH(I, K, 1) = CC(I, 1, K)
        ENDDO
      ENDDO

      IDL = 2 - IDO
      INC = 0
      DO L = 2, IPPH
        LC = IPP2 - L
        IDL = IDL + IDO
        DO IK = 1, IDL1
          C2(IK, L)  = CH2(IK, 1) + WA(IDL - 1) * CH2(IK, 2)
          C2(IK, LC) = -WA(IDL) * CH2(IK, IP)
        ENDDO
        IDLJ = IDL
        INC = INC + IDO
        DO J = 3, IPPH
          JC = IPP2 - J
          IDLJ = IDLJ + INC
          IF (IDLJ .GT. IDP) IDLJ = IDLJ - IDP
          WAR = WA(IDLJ - 1)
          WAI = WA(IDLJ)
          DO IK = 1, IDL1
            C2(IK, L)  = C2(IK, L)  + WAR * CH2(IK, J)
            C2(IK, LC) = C2(IK, LC) - WAI * CH2(IK, JC)
          ENDDO
        ENDDO
      ENDDO
      END SUBROUTINE PASSF_DYN_KERN

      PROGRAM PERF_DYN_VIEW_RUNTIME_EXTENT
      IMPLICIT NONE
      INTEGER, PARAMETER :: IDO = 64, IP = 7, L1 = 32, IDL1 = IDO * L1
      INTEGER, PARAMETER :: NITER = 6000
      DOUBLE PRECISION :: CC(IDO, IP, L1), CH(IDO, L1, IP)
      DOUBLE PRECISION :: C2(IDL1, IP), WA(IDO * IP + 4)
      INTEGER :: IT, I, J, K

      DO K = 1, L1
        DO J = 1, IP
          DO I = 1, IDO
            CC(I, J, K) = 0.25D0 + 1.0D-3 * DBLE(I + J + K)
            CH(I, K, J) = 0.0D0
          ENDDO
        ENDDO
      ENDDO
      DO I = 1, IDO * IP + 4
        WA(I) = 0.75D0 - 1.0D-4 * DBLE(I)
      ENDDO
      DO J = 1, IP
        DO I = 1, IDL1
          C2(I, J) = 0.0D0
        ENDDO
      ENDDO

      DO IT = 1, NITER
        CALL PASSF_DYN_KERN(IDO, IP, L1, IDL1, CC, CH, C2, CH, WA)
        CC(1, 1, 1) = C2(1, 2) * 0.999999D0
      ENDDO
      PRINT '(ES20.12)', C2(1, 2) + C2(IDL1, IP) + CH(IDO, L1, 1)
      END PROGRAM PERF_DYN_VIEW_RUNTIME_EXTENT
