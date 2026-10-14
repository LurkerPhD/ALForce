! gap_io_specifier_component_value — an I/O specifier whose VALUE is a
! derived-type COMPONENT must keep the component designator.
!
! 判别轴 = 说明符的值是**组件指定符** `x%comp`(而不是普通变量)。生成端曾把
! 组件名丢掉、只发基名 `x`(→ `inquire(u).size(x)`), 而普通变量作说明符值
! 一路正确 ⇒ 对照臂已存在, 本案例只测"值是组件"这一轴。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — size(box&) 没有匹配的重载)

module gap_iospec_m
  implicit none
  type :: box
     integer :: filesize
  end type box
contains
  subroutine check()
    type(box) :: x
    integer :: iunit, istat
    x%filesize = 0
    open(newunit=iunit, status='scratch')
    write(iunit, *) 'hello'
    rewind(iunit)
    ! size= 的值是一个组件: 必须发成 x.filesize, 不是 x
    inquire(unit=iunit, size=x%filesize, iostat=istat)
    if (x%filesize > 0 .and. istat == 0) then
       print *, 'PASS'
    else
       print *, 'FAIL'
    end if
    close(iunit)
  end subroutine check
end module gap_iospec_m

program gap_io_specifier_component_value
  use gap_iospec_m
  implicit none
  call check()
end program gap_io_specifier_component_value
