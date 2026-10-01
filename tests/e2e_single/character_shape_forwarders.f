C     Every CHARACTER intrinsic must accept every CHARACTER shape the
C     emitter produces, and a COMMON-block CHARACTER is one of them.
C
C     A COMMON member is emitted as `common_ref<T>` (the byte-offset binder
C     the COMMON layout needs), and C++ template deduction cannot see
C     through its conversion operator -- so `f2c::len<f2c_i4>(x)` finds no
C     overload:
C
C         error: no matching function for call to
C           len<f2c_i4>(f2c::common_ref<f2c::fstring<20>>&)
C
C     The shape is not special to LEN.  LEN was simply the one that got
C     reported, and it has now been repaired three times -- each time by
C     adding ONE shape (the character-array overloads, the default-integer
C     return kind, the farrs spelling) in response to ONE corpus failure.
C     Its sibling LEN_TRIM has carried a generic `common_ref<T>` forwarder
C     since the commit that found the shape, and INDEX / TRIM / `//` have
C     theirs; LEN, ICHAR, LNBLNK, ADJUSTL and ADJUSTR have none.  The set
C     was enumerated for the bit intrinsics (common.h has a complete
C     forwarder block for them) and never for the character intrinsics.
C
C     `LEN(TRIM(x))` is a second, independent hole: TRIM returns
C     std::string and LEN has no std::string overload, though LEN_TRIM has.
C
C     A COMMON CHARACTER is ordinary Fortran (NASTRAN-95 declares many), so
C     this is written as Fortran and gfortran supplies the answer.  Every
C     (intrinsic x shape) cell is exercised here, so that removing one
C     forwarder cannot pass by leaving another shape as the only caller.
C
C     LNBLNK is deliberately absent: it is a gfortran extension that ifort
C     rejects ("This name does not have a type"), so it cannot appear in a
C     fixture that must build under both compilers.  Its forwarder is absent
C     with it — a forwarder no fixture can exercise would be speculative.
      PROGRAM CHARSHAPES
      IMPLICIT NONE
      CHARACTER*20 CCOM
      CHARACTER*20 CLOC
      CHARACTER*20 CINS
      CHARACTER*1  CONE
      COMMON /SHAPEC/ CCOM
      COMMON /ONEC/ CONE
      INTEGER NC, NL, ND, NI, NLT, NIDX, NTR

      CCOM = 'abcdef'
      CLOC = 'abcdef'
      CONE = 'Q'

C     ── LEN over every shape the emitter makes ──
      NC = LEN(CCOM)
      NL = LEN(CLOC)
      CALL DUMMYLEN(CCOM, ND)
      WRITE (*,30) ' len common_ref:  ', NC
      WRITE (*,30) ' len local:       ', NL
      WRITE (*,30) ' len dummy:       ', ND

C     ── The rest of the character intrinsics, on the same shape ──
      NIDX = INDEX(CCOM, 'cd')
      WRITE (*,30) ' index common_ref:', NIDX
      NI = ICHAR(CONE)
      WRITE (*,30) ' ichar common_ref:', NI
      NLT = LEN_TRIM(CCOM)
      WRITE (*,30) ' len_trim common: ', NLT

C     ── TRIM / ADJUSTL / ADJUSTR over the COMMON member, and the LEN of a
C        TRIM result (a std::string, not an fstring). ──
      CCOM = '  ab  '
      WRITE (*,20) ' trim common_ref: [', TRIM(CCOM), ']'
      NTR = LEN(TRIM(CCOM))
      WRITE (*,30) ' len(trim()):     ', NTR
      CINS = ADJUSTL(CCOM)
      WRITE (*,20) ' adjustl common:  [', CINS, ']'
      CINS = ADJUSTR(CCOM)
      WRITE (*,20) ' adjstr common:   [', CINS, ']'

C     ── Reverse red line: an untouched local CHARACTER keeps its declared
C        length, so a fix that returned a literal cannot pass. ──
      CLOC = 'xy'
      NL = LEN(CLOC)
      WRITE (*,30) ' len local again: ', NL

   20 FORMAT (A,A,A)
   30 FORMAT (A,I4)
      END

      SUBROUTINE DUMMYLEN(A, N)
      IMPLICIT NONE
      CHARACTER*(*) A
      INTEGER N
      N = LEN(A)
      RETURN
      END
