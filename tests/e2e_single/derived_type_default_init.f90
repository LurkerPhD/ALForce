! Default initialization in derived types
module def_init_mod
  implicit none

  ! Type with default values
  type :: config
    integer :: mode = 1
    real :: tolerance = 1.0e-6
    logical :: verbose = .false.
  end type config

  ! Array component with default
  type :: settings
    integer :: flags(3) = (/1, 1, 0/)
    real :: threshold = 0.5
  end type settings

contains

  subroutine show_config(cfg)
    type(config), intent(in) :: cfg
    write(6, '(i3, e10.3, l2)') cfg%mode, cfg%tolerance, cfg%verbose
  end subroutine show_config

  subroutine show_settings(s)
    type(settings), intent(in) :: s
    write(6, '(3i2, f5.2)') s%flags, s%threshold
  end subroutine show_settings

end module def_init_mod

program test_default_init
  use def_init_mod
  implicit none

  ! Default-initialized
  type(config) :: cfg1
  ! Explicit override
  type(config) :: cfg2 = config(mode=2, tolerance=1.0e-3, verbose=.true.)
  type(settings) :: s

  write(6, '(a)') 'Default config:'
  call show_config(cfg1)

  write(6, '(a)') 'Custom config:'
  call show_config(cfg2)

  write(6, '(a)') 'Default settings:'
  call show_settings(s)

  ! Partially override
  s%flags(1) = 0
  s%threshold = 0.1
  write(6, '(a)') 'Modified settings:'
  call show_settings(s)
end program test_default_init
