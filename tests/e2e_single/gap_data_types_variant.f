      program prog
      implicit none
c
c Discriminating variant for the data_types fix:
c INTEGER*1 (BYTE) list-directed output must use a dedicated 5-char
c field (" %4d") with matching est/col_pos bookkeeping, exactly like
c INTEGER*2/4/8.  A proxy fix that only patches the generic
c is_integral_v print path (without the per-type column tracking)
c still yields the right VALUES but over-estimates the field width,
c so ifort's 80-column record wrapping splits this single line into
c several — a DIFF this test catches.
c
      integer*1 v(16)
      integer i
      data v /16*127/
      write(6, *) (v(i), i=1,16)
      end
