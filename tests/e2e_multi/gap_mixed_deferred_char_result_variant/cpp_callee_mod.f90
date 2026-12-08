function cpp_format_tag(tag, code) result(msg)
    implicit none
    character(len=*), intent(in) :: tag
    integer, intent(in) :: code
    character(len=:), allocatable :: msg

    if (code == 0) then
        msg = ''
        return
    end if
    if (code < 0) then
        msg = 'NEG:' // trim(tag)
    else
        msg = 'POS:' // trim(tag) // ':OK'
    end if
end function cpp_format_tag
