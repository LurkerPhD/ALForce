c     Discriminating variant of gap_unf_scratch_rewind_cpp_read_2.
c     The named side file is opened FIRST and written with MORE records
c     than the SCRATCH connection, so every cheap "which fd is the
c     SCRATCH?" heuristic points at the WRONG file:
c       - lowest-fd / first-opened  -> sidefile.bin (opened first)
c       - non-empty / largest file  -> sidefile.bin (100 records vs 5)
c     The fix must identify the SCRATCH unit through the Fortran
c     runtime's own unit->file authority (gfortran INQUIRE(FILE=)
c     exclusion of named connections; ifort for_inquire NAME bridge),
c     never from file size, fd order or path location.
      subroutine prepare(unt, nterms)
      implicit none
      integer :: unt, nterms
      integer :: i, j, k, u2, n2
      real(8) :: val
      n2 = 100
      u2 = 11
      open(unit=u2, file='sidefile.bin', form='unformatted',
     &     action='readwrite', status='replace')
      do k = 1, n2
         write(u2) k, k * 1000, 1.0d0 * k
      enddo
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
