function ext_describe(code) result(msg)
    implicit none
    integer, intent(in) :: code
    character(len=:), allocatable :: msg

    if (code == 7) then
        msg = 'EXT:SEVEN'
    else
        msg = 'EXT:OTHER'
    end if
end function ext_describe
