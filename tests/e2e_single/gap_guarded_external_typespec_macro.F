! Provenance: benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
!   (#ifdef NF_INT1_T wrapping subroutines declaring `NF_INT1_T value` and
!   `NF_INT1_T value(MAX_NELS)`, where `NF_INT1_T` is an external type-spec
!   macro supplied by build config when supported and undefined otherwise.)

#ifdef EXT_INT1_T
      subroutine guarded_sub(out_val)
      implicit none
      integer out_val
      EXT_INT1_T value
      EXT_INT1_T arr(4)
      interface
        subroutine set_out(x)
          integer, intent(out) :: x
        end subroutine set_out
      end interface
      value = 1
      arr(1) = value
      call set_out(value)
      out_val = arr(1)
      end
#endif

      subroutine set_out(x)
      implicit none
      integer, intent(out) :: x
      x = 1
      end

      subroutine active_sub(a, b)
      implicit none
      integer a, b
      b = a * 3 + 7
      end

      program main
      implicit none
      integer res
#ifdef EXT_INT1_T
      integer tmp
      call guarded_sub(tmp)
#endif
      call active_sub(5, res)
      write(*, *) res
      end
