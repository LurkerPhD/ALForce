c     Cray Pointer + COMMON + EQUIVALENCE all mixed together
c     This is a realistic legacy code pattern (ifort)
      program prog
c     COMMON block with raw data
      integer*8 icray
      real buffer(8)
      common /workspace/ icray, buffer

c     Local variables with EQUIVALENCE into COMMON
      real work1(4), work2(4)
      equivalence (buffer(1), work1(1))
      equivalence (buffer(5), work2(1))

c     Cray pointer using the integer in COMMON
      pointer (icray, dyn_array)
      dimension dyn_array(1)   ! size will be determined at runtime

c     Initialize buffer via work arrays
      do i=1,4
        work1(i) = real(i)
        work2(i) = real(i + 40)
      enddo

      write(6, '(a)') 'Buffer via COMMON + EQUIVALENCE:'
      write(6, '(8f6.1)') buffer

c     Now use Cray pointer to point to buffer
      icray = loc(buffer(3))
c     dyn_array(1) = buffer(3), dyn_array(2) = buffer(4), etc.
      write(6, '(a)') 'Accessed via Cray pointer:'
      write(6, '(3f6.1)') dyn_array(1), dyn_array(2), dyn_array(3)

c     Modify through Cray pointer
      dyn_array(1) = 77.0
      dyn_array(2) = 88.0

c     See the effect via EQUIVALENCE names
      write(6, '(a)') 'After Cray pointer modification:'
      write(6, '(4f6.1)') work1
      write(6, '(4f6.1)') work2

c     Call subroutine that also uses this COMMON
      call sub_worker()
      write(6, '(a)') 'After sub_worker:'
      write(6, '(8f6.1)') buffer
      end

      subroutine sub_worker()
c     Same COMMON layout
      integer*8 icray
      real buffer(8)
      common /workspace/ icray, buffer

      real work1(4), work2(4)
      equivalence (buffer(1), work1(1))
      equivalence (buffer(5), work2(1))

      pointer (icray, dyn_array)
      dimension dyn_array(1)

      work1(1) = -1.0
      work2(4) = -99.0
      end
