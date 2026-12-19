module m_bind_c_opt_const
  use, intrinsic :: iso_c_binding, only : c_int
  implicit none

  type, bind(c) :: cfg_t
    integer(c_int) :: x
  end type cfg_t

contains

  function api_fn(cfg) result(res) bind(c, name="gap_bind_c_opt_api_fn")
    type(cfg_t), intent(in), optional :: cfg
    integer(c_int) :: res
    res = helper(cfg)
  end function api_fn

  pure function helper(cfg) result(v)
    type(cfg_t), intent(in), optional :: cfg
    integer(c_int) :: v
    if (present(cfg)) then
      v = cfg%x
    else
      v = -1_c_int
    end if
  end function helper

end module m_bind_c_opt_const

program gap_bind_c_optional_const_forward
  use, intrinsic :: iso_c_binding, only : c_int
  use m_bind_c_opt_const, only : cfg_t, api_fn
  implicit none
  type(cfg_t) :: c

  c%x = 7_c_int
  print '(a,i0)', 'absent=', api_fn()
  print '(a,i0)', 'present=', api_fn(c)
end program gap_bind_c_optional_const_forward
