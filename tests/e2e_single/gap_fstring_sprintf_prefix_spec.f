C gap_fstring_sprintf_prefix_spec.f
C Source: benchmarks/NASTRAN-95/source/mds/forwrt.f (label 800/906)
C Prod cycle: forwrt   Failure: DIFF (D01-01-1A)
C
C Root cause: WRITE to a CHARACTER variable with a format whose first
C data-edit descriptor is preceded by a literal prefix, e.g.
C   FORMAT('(',A2,I2,A1,I2,'.',I2,')')
C alforce emits f2c::sprintf(tform, "('(',A2,...)"), pfact, ...
C where the parsed spec for A2 is "(%2s" (literal '(' glued to the
C descriptor).  sprintf_builder::operator,() dispatches fstring A
C format by checking spec.front()=='%'; the '(' prefix defeats that
C check, so the value falls into snprintf(...,"%s",...) which reads
C past the fixed-length CHARACTER (not NUL-terminated) into adjacent
C static storage.  In the NASTRAN binary the neighboring static
C variables (H,E,D,X,F,I,G,A,P chars) contain non-NUL bytes, so the
C formatted line ends up with garbage: "(1PPAGIFXDEH 6E13. 6)" and
C the displacement-vector numbers are emitted as raw bytes.
C
C The DATA-initialized CHARACTER variables below are all emitted as
C static fstring in the generated C++ (same pattern as forwrt.f), so
C PFACT.data() is adjacent to non-NUL static bytes in the BSS segment.
C
C Fortran:   OK (compile & run, prints formatted TFORM)
C alforce:   FAIL (C++ runtime DIFF — TFORM polluted by adjacent static bytes)
      PROGRAM GAP_FSTRING_SPRINTF_PREFIX_SPEC
      CHARACTER*1 H, E, D, X, F, I, G, A, P
      CHARACTER*2 PFACT
      CHARACTER*132 TFORM
      CHARACTER*1 FORM(10)
      DATA H,E,D,X,F,I,G,A,P / 'H','E','D','X','F','I','G','A','P' /
      DATA PFACT / '1P' /
      FORM(1) = 'G'
      WRITE (TFORM, 906) PFACT, 6, FORM(1), 13, 6
  906 FORMAT('(',A2,I2,A1,I2,'.',I2,')')
      WRITE (*, 901) TFORM
  901 FORMAT('TFORM=[',A132,']')
      END
