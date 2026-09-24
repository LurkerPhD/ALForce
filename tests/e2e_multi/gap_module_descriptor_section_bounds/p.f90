      PROGRAM P
!     A USE-imported module ALLOCATABLE array is stored as the byte-exact
!     native-descriptor mirror (f2c::fortran_array), NOT as f2c::arr, and
!     the two containers spell an ELIDED section bound differently:
!       f2c::arr           resolves an open-bound TAG (f2c::sec::all/upto/from)
!       f2c::fortran_array keeps its own 0 marker (its slices cross the
!                          native ABI to other converted units, so that
!                          marker is a contract, not a spelling)
!     Regression this pins: converting the 0 sentinel to a tag is only
!     correct for the container that resolves tags.  Applying it to the
!     descriptor too is a C++ build failure, not a wrong value, because
!     fortran_array has no tag overloads.
!     Every section below spans a different part of AA, and the sums are
!     exact, so a mis-selected section changes the number.
      USE MD
      INTEGER I, J
      ALLOCATE(AA(3,4))
      DO J = 1, 4
        DO I = 1, 3
          AA(I,J) = I + 10*J
        ENDDO
      ENDDO
!     (a) whole array
      WRITE (*,*) SUM(AA(:,:))
!     (b) one row, whole extent  -> this is the elided-bound case
      WRITE (*,*) SUM(AA(2,:))
!     (c) one row, partial extent
      WRITE (*,*) SUM(AA(2,1:2))
!     (d) whole extent, one column
      WRITE (*,*) SUM(AA(:,3))
      END
