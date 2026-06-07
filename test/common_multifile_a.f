c     Multi-file COMMON block sharing (simulates partial conversion)
c     File A: This file stays as Fortran. It declares COMMON and uses it.
c     File B: common_multifile_b.f uses the same COMMON.
c     When B is converted to C++, it must produce a struct with matching
c     layout and the correct symbol name for the linker.

      subroutine f_init_common()
c     Initialize COMMON from the Fortran side
      common /shared_data/ x, y, n
      real x, y
      integer n

      x = 3.14
      y = 2.71
      n = 42
      end

      subroutine f_print_common()
c     Read COMMON from the Fortran side
      common /shared_data/ x, y, n
      real x, y
      integer n

      write(6, '(a,2f8.4,i5)') 'Fortran reads: ', x, y, n
      end

      subroutine f_modify_common()
c     Modify COMMON from the Fortran side
      common /shared_data/ x, y, n
      real x, y
      integer n

      x = x * 2.0
      y = y + 10.0
      n = n + 100
      end

c     This would be the main program - when splitting,
c     one side calls the other
      program test_shared
      call f_init_common()
      call f_print_common()

c     Simulate: C++ side also reads/modifies (via equivalent global struct)
c     In real scenario, c_use_common() would be compiled from C++.
c     For this test, we use another Fortran subroutine to simulate.
      call c_simulated_use()
      call f_print_common()

      call f_modify_common()
      call f_print_common()
      end

c     This subroutine simulates what the converted C++ code would do
      subroutine c_simulated_use()
c     Same COMMON layout - this is what the C++ side would declare
c     as an extern struct
      common /shared_data/ x, y, n
      real x, y
      integer n

      write(6, '(a,2f8.4,i5)') 'C++ simulated: ', x, y, n
c     C++ side modifies the COMMON
      x = 99.9
      n = 999
      end
