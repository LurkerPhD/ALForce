subroutine run_consumer(ok_mod, ok_zero, ok_tbp, ok_iface, ok_pptr)
    use native_variant_mod, only : native_format_tag, base_msg_t, ext_msg_t
    implicit none
    integer, intent(out) :: ok_mod, ok_zero, ok_tbp, ok_iface, ok_pptr

    interface
        function ext_describe(code) result(msg)
            integer, intent(in) :: code
            character(len=:), allocatable :: msg
        end function ext_describe
    end interface

    class(base_msg_t), allocatable :: obj
    procedure(ext_describe), pointer :: pp
    character(len=:), allocatable :: s

    s = native_format_tag('alpha', 1)
    if (allocated(s) .and. s == '[alpha]' .and. len(s) == 7) then
        ok_mod = 1
    else
        ok_mod = 0
    end if

    s = native_format_tag('ignored', 0)
    if (allocated(s) .and. len(s) == 0) then
        ok_zero = 1
    else
        ok_zero = 0
    end if

    allocate(ext_msg_t :: obj)
    s = obj%describe('p', 2)
    if (allocated(s) .and. s == 'ext:p:nonzero' .and. len(s) == 13) then
        ok_tbp = 1
    else
        ok_tbp = 0
    end if

    s = ext_describe(7)
    if (allocated(s) .and. s == 'EXT:SEVEN' .and. len(s) == 9) then
        ok_iface = 1
    else
        ok_iface = 0
    end if

    pp => ext_describe
    s = pp(9)
    if (allocated(s) .and. s == 'EXT:OTHER' .and. len(s) == 9) then
        ok_pptr = 1
    else
        ok_pptr = 0
    end if
end subroutine run_consumer
