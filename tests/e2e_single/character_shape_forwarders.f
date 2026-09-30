C     LEN must accept every CHARACTER shape the emitter produces, and a
C     COMMON-block CHARACTER is one of them.
C
C     A COMMON member is emitted as `common_ref<T>` (the byte-offset binder
C     the COMMON layout needs), and template deduction cannot see through
C     its conversion operator -- so `f2c::len<f2c_i4>(x)` finds no overload:
C
C         error: no matching function for call to
C           len<f2c_i4>(f2c::common_ref<f2c::fstring<20>>&)
C
C     The same shape is already handled for LEN_TRIM (whose forwarder was
C     added when an assumed-length dummy and a COMMON member were found to
C     be "two more shapes the emitter produces"), and for INDEX, TRIM and
C     operator+ in common.h.  LEN was simply never given one -- the earlier
C     fix repaired the function that had been reported, not the set of
C     functions that can meet the shape.
C
C     A COMMON CHARACTER is ordinary Fortran (NASTRAN-95 declares many), so
C     this is written as Fortran and gfortran supplies the answer.  Every
C     shape is exercised here so that removing one forwarder cannot pass by
C     leaving another shape as the only caller.
      PROGRAM CHARSHAPES
      IMPLICIT NONE
      CHARACTER*20 CCOM
      CHARACTER*20 CLOC
      COMMON /SHAPEC/ CCOM
      INTEGER NC, NL, ND, NI, NT
      INTEGER NLT

      CCOM = 'abcdef'
      CLOC = 'abcdef'

C     ── LEN over every shape the emitter makes ──
      NC = LEN(CCOM)
      NL = LEN(CLOC)
      WRITE (*,30) ' len common_ref:  ', NC
      WRITE (*,30) ' len local:       ', NL
      CALL DUMMYLEN(ND)
      WRITE (*,30) ' len dummy:       ', ND

C     ── The neighbours that already work, so a change to the shape set
C        keeps them working ──
      NI = INDEX(CCOM, 'cd')
      WRITE (*,30) ' index common_ref:', NI

      CCOM = 'abc   '
      NLT = LEN_TRIM(CCOM)
      WRITE (*,30) ' len_trim common: ', NLT

      CCOM = 'xy  '
      WRITE (*,20) ' trim common_ref: [', TRIM(CCOM)//'z]'
      NT = LEN_TRIM(TRIM(CCOM))
      WRITE (*,30) ' len_trim(trim()):', NT

   20 FORMAT (A,A,A)
   30 FORMAT (A,I4)
      END

      SUBROUTINE DUMMYLEN(N)
      IMPLICIT NONE
      CHARACTER*(*) A
      INTEGER N
      A = 'abcdef'
      N = LEN(A)
      RETURN
      END
