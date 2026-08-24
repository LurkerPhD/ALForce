c     Mimics MYSTRAN SOLVE_GOA: open a STATUS='SCRATCH' unformatted
c     file, write NTERMS records of (row, col, value), then REWIND so
c     a subsequent converted C++ READ starts at record 1.  The SCRATCH
c     connection has no external file name, which is exactly the
c     MYSTRAN pattern (OPEN(SCR(1),STATUS='SCRATCH',FORM='UNFORMATTED',
c     ACTION='READWRITE') followed by WRITE/REWIND, then
c     READ_MATRIX_2 reading the records back).
      subroutine prepare(unt, nterms)
      implicit none
      integer :: unt, nterms
      integer :: i, j, k
      real(8) :: val
      open(unt, status='scratch', form='unformatted',
     &     action='readwrite')
      do k = 1, nterms
         i = k
         j = k * 10
         val = 0.5d0 * k
         write(unt) i, j, val
      enddo
      rewind(unt)
      end
