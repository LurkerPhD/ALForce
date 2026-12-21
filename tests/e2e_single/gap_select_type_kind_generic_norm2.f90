module m_env
   implicit none
   integer, parameter :: wp = selected_real_kind(15)
end module m_env

module m_fmt
   use m_env, only : wp
   implicit none
   private
   public :: format_string

   interface format_string
      module procedure :: format_string_int
      module procedure :: format_string_real_dp
   end interface format_string

contains

   pure function format_string_real_dp(val, fmt) result(str)
      real(wp), intent(in) :: val
      character(len=*), intent(in) :: fmt
      character(len=:), allocatable :: str
      character(len=128) :: buf
      integer :: stat

      write(buf, fmt, iostat=stat) val
      if (stat == 0) then
         str = trim(buf)
      else
         str = "*"
      end if
   end function format_string_real_dp

   pure function format_string_int(val, fmt) result(str)
      integer, intent(in) :: val
      character(len=*), intent(in) :: fmt
      character(len=:), allocatable :: str
      character(len=128) :: buf
      integer :: stat

      write(buf, fmt, iostat=stat) val
      if (stat == 0) then
         str = trim(buf)
      else
         str = "*"
      end if
   end function format_string_int

end module m_fmt

program gap_select_type_kind_generic_norm2
   use m_env, only : wp
   use m_fmt, only : format_string
   implicit none
   type :: entry_t
      class(*), allocatable :: raw(:)
   end type entry_t
   type(entry_t) :: actual, reference
   character(len=:), allocatable :: out

   actual%raw = [1.0_wp, 2.0_wp]
   reference%raw = [4.0_wp, 6.0_wp]

   select type(aval => actual%raw)
   type is (real(wp))
      select type(rval => reference%raw)
      type is (real(wp))
         out = format_string(norm2(rval - aval), "(f10.6)")
      end select
   end select

   if (adjustl(out) /= "5.000000") then
      write(*, "(a)") "FAIL: " // out
      stop 1
   end if
   write(*, "(a)") "PASS: " // adjustl(out)
end program gap_select_type_kind_generic_norm2
