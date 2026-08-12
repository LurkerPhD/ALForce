C gap_internal_write_eformat.f — WRITE to an internal-file CHARACTER
C variable with an E (floating) format: the C++ translation emits
C garbage / empty output instead of the formatted numbers.
C Source: benchmarks/NASTRAN-95/source/mds/forwrt.f
C   FORWRT interprets a FORMAT character array and builds a dynamic
C   TFORM string (e.g. "(1PE14.7)"), then does
C     WRITE( LINE(ICOL:LAST), TFORM ) (DATA(KK),KK=NCNT,NEND)
C   which deepf2c lowers to f2c::sprintf(line, icol, last, tform).
C Prod cycle: forwrt (mds)  Failure: DIFF (D01-01-1A)
C   DISPLACEMENT VECTOR floating fields print as raw garbage bytes
C   (21 diffs; C++ .out is 1736 lines vs 795 golden).
C
C Root cause: src/runtime/write.h fortran_format_to_printf() encodes
C E/D/G/Z format specs as control-character markers ("\x01E12.4,0")
C with NO '%'.  The external-WRITE path (write_builder::write_one_fmt,
C write.h ~line 1506) parses these markers, but the internal-WRITE path
C (sprintf_builder::parse_format, write.h ~line 2761) only splits on '%',
C so specs stays empty and operator,() reads specs[0] out of bounds
C (undefined behavior) -> the formatted value becomes garbage/empty.
C
C Fortran:   PASS (prints " 0.1500E+01 -0.2500E+01  0.3000E+01")
C deepf2c:   FAIL (prints nothing / garbage) — DIFF
      PROGRAM GAP_INTERNAL_WRITE_EFORMAT
      CHARACTER*40 LINE
      REAL X(3)
      DATA X / 1.5, -2.5, 3.0 /
      LINE = ' '
      WRITE(LINE,'(1X,3E12.4)') X
      WRITE(*,'(A40)') LINE
      END
