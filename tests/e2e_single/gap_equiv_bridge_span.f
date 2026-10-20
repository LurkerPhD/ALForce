C CODEGEN_CHECK
C gap: EQUIVALENCE buffer must span every view bound into it.
C
C   INTEGER A(15), B(10), C(10)
C   EQUIVALENCE (B(1),A(1)), (C(1),A(11))
C
C B is the overflow-triggering primary (A(15) > B(10)) and becomes a
C buffer-redirect primary.  C is a bridge primary: C(1) aligns with
C A(11) (byte 40), so C's 10-element view covers [40, 80).  The buffer
C was sized from the BFS layout of redirect primaries only (B + A →
C 60 bytes), silently leaving C's [40, 80) view past the end of
C _f2c_equiv_b.  The storage span must cover the whole equivalence
C component (80 bytes = A[0,60) ∪ C[40,80)).
C     The buffer name is scoped by the OWNING unit (``_f2c_equiv_<unit>_<root>``,
C     see ``_equiv_buf_name``): two contained procedures of one file that each
C     redirect the same root need two buffers, and this unit's scope is ``t``.
C CHECK[I4]: HAS _f2c_equiv_t_b[80]
C CHECK[I8]: HAS _f2c_equiv_t_b[160]
      PROGRAM T
      INTEGER A(15), B(10), C(10)
      EQUIVALENCE (B(1),A(1)), (C(1),A(11))
      data B /1,2,3,4,5,6,7,8,9,10/
      data C /11,12,13,14,15,16,17,18,19,20/
      END
