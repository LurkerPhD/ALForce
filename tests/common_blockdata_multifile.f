c     Multi-file COMMON with BLOCK DATA initialization (partial conversion)
c     BLOCK DATA initializes COMMON. When converting, the C++ side must
c     produce equivalent static initialization of the global struct.

      block data init_shared
c     BLOCK DATA: initializes COMMON before main() runs
      common /config/ mode, tolerance, max_iter
      integer mode, max_iter
      real tolerance
      data mode /2/
      data tolerance /1.0e-6/
      data max_iter /500/
      end

c     Fortran subroutine that uses the BLOCK DATA-initialized COMMON
      subroutine f_read_config()
      common /config/ mode, tolerance, max_iter
      integer mode, max_iter
      real tolerance
      write(6, '(a,i3,e12.4,i5)') 'Config: ', mode, tolerance, max_iter
      end

c     Simulated C++ side that would also access this COMMON
      subroutine cpp_read_config()
      common /config/ mode, tolerance, max_iter
      integer mode, max_iter
      real tolerance
c     If C++ side, must match BLOCK DATA initialization
      write(6, '(a,i3,e12.4,i5)') 'C++ reads: ', mode, tolerance, max_iter
      mode = 3
      end

      program test_blockdata_shared
      call f_read_config()
      call cpp_read_config()
      call f_read_config()
      end
