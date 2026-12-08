module native_variant_mod
    implicit none
    private
    public :: native_format_tag, base_msg_t, ext_msg_t

    type :: base_msg_t
        integer :: tag = 1
    contains
        procedure :: describe => base_describe
    end type base_msg_t

    type, extends(base_msg_t) :: ext_msg_t
    contains
        procedure :: describe => ext_msg_describe
    end type ext_msg_t

contains

    function native_format_tag(tag, code) result(msg)
        character(len=*), intent(in) :: tag
        integer, intent(in) :: code
        character(len=:), allocatable :: msg

        if (code == 0) then
            msg = ''
        else if (code > 0) then
            msg = '[' // trim(tag) // ']'
        else
            msg = 'ERR:' // trim(tag)
        end if
    end function native_format_tag

    function base_describe(me, prefix, code) result(msg)
        class(base_msg_t), intent(in) :: me
        character(len=*), intent(in) :: prefix
        integer, intent(in) :: code
        character(len=:), allocatable :: msg

        if (code == 0) then
            msg = 'base:' // trim(prefix) // ':0'
        else
            msg = 'base:' // trim(prefix) // ':nonzero'
        end if
    end function base_describe

    function ext_msg_describe(me, prefix, code) result(msg)
        class(ext_msg_t), intent(in) :: me
        character(len=*), intent(in) :: prefix
        integer, intent(in) :: code
        character(len=:), allocatable :: msg

        if (code == 0) then
            msg = 'ext:' // trim(prefix) // ':0'
        else
            msg = 'ext:' // trim(prefix) // ':nonzero'
        end if
    end function ext_msg_describe

end module native_variant_mod
