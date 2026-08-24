c     Converted to C++ (see f2c_convert.txt).  Reads NTERMS unformatted
c     records of (row, col, value) written by the native-Fortran
c     prepare().  A converted READ must start at the native REWIND
c     position (record 1) and read all NTERMS records — the same
c     READ(UNT,IOSTAT=IOCHK) I2_MATOUT(K), J_MATOUT(K), MATOUT(K) loop
c     as MYSTRAN READ_MATRIX_2.  Bug: with a second Fortran-opened file
c     connected (prepare opens sidefile.bin), the C++ fd-table scan is
c     ambiguous, so every converted READ reports IOSTAT=-1 (EOF) from
c     record 1 on.
      subroutine read_mat(unt, nterms)
      implicit none
      integer :: unt, nterms
      integer :: i, j, k, iochk, ierror
      real(8) :: val
      ierror = 0
      do k = 1, nterms
         read(unt, iostat=iochk) i, j, val
         if (iochk /= 0) then
            write(6, '(a,i4,a,i8)') 'READ_MAT: iostat=', iochk,
     &           ' at record', k
            ierror = ierror + 1
         else
            write(6, '(a,i4,i4,f12.6)') 'READ_MAT: ok', i, j, val
         endif
      enddo
      write(6, '(a,i4)') 'READ_MAT: ierror=', ierror
      end
