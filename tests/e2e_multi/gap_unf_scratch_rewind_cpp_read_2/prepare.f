c     Mimics MYSTRAN SOLVE_GOA in the FULL mixed build: open a
c     STATUS='SCRATCH' unformatted file, write NTERMS records of
c     (row, col, value), then REWIND so a subsequent converted C++ READ
c     starts at record 1.  Unlike the single-file gap_unf_scratch_
c     rewind_cpp_read, a SECOND unformatted file is ALSO opened by the
c     native Fortran side and left open — exactly the production
c     situation (MYSTRAN has the input .DAT, .F06, .ERR, OP2 and L1*
c     files connected while SOLVE_GOA runs).  The C++ UnitManager
c     adopts a nameless SCRATCH unit by scanning the process fd table,
c     and the scan refuses to guess when MORE THAN ONE external regular
c     file is owned by the Fortran runtime — with two connections the
c     adoption is ambiguous, so the converted READ never sees the unit
c     and reports IOSTAT=-1 (EOF) from record 1 on.
      subroutine prepare(unt, nterms)
      implicit none
      integer :: unt, nterms
      integer :: i, j, k, u2
      real(8) :: val
      open(unt, status='scratch', form='unformatted',
     &     action='readwrite')
      u2 = 11
      open(unit=u2, file='sidefile.bin', form='unformatted',
     &     action='readwrite', status='replace')
      do k = 1, nterms
         i = k
         j = k * 10
         val = 0.5d0 * k
         write(unt) i, j, val
      enddo
      rewind(unt)
      end
