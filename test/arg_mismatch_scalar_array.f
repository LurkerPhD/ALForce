c     Argument mismatch: Scalar/array and array dimension mismatch
c     ifort commonly allows passing a scalar where array is expected,
c     and passing arrays of different shapes/dimensions.

      subroutine sub_expects_array(arr, n)
      integer n
      real arr(n)
      integer i
      do i=1,n
        write(6, '(f6.1$)') arr(i)
      enddo
      write(6, *)
      end

      subroutine sub_expects_scalar(x)
      real x
      write(6, '(f6.1)') x
      end

      subroutine sub_expects_2d(mat, m, n)
      integer m, n
      real mat(m, n)
c     Access as flat 1D (column major)
      write(6, '(6f6.1)') mat
      end

      subroutine sub_expects_1d(arr, n)
      integer n
      real arr(n)
      write(6, '(6f6.1)') (arr(i), i=1,n)
      end

      program prog
      real scalar
      real arr1d(6)
      real arr2d(2, 3)
      integer i, j

      scalar = 42.0
      do i=1,6
        arr1d(i) = real(i)
      enddo
      do j=1,3
        do i=1,2
          arr2d(i,j) = real(i + j*10)
        enddo
      enddo

c     Pass SCALAR where 1D ARRAY expected (ifort: treated as array of size 1)
      write(6, '(a)') 'Scalar passed where array(1) expected:'
      call sub_expects_array(scalar, 1)

c     Pass 1D ARRAY where SCALAR expected (ifort: uses first element)
      write(6, '(a)') 'Array passed where scalar expected:'
      call sub_expects_scalar(arr1d)

c     Pass 2D ARRAY where 1D expected
c     (ifort: flat memory, column-major order is contiguous)
      write(6, '(a)') '2D array passed where 1D(6) expected:'
      call sub_expects_1d(arr2d, 6)

c     Pass 1D ARRAY where 2D expected (different shape interpretation)
      write(6, '(a)') '1D array passed where 2D(2,3) expected:'
      call sub_expects_2d(arr1d, 2, 3)

c     Pass array with SMALLER dimension than expected
c     (subroutine reads beyond actual array bounds)
      write(6, '(a)') 'Array(3) passed where size=6 expected (UB!):'
      call sub_expects_array(arr1d, 3)

c     Pass sub-array (starting from middle element)
      write(6, '(a)') 'Sub-array arr(3) passed as array(4):'
      call sub_expects_array(arr1d(3), 4)
      end
