! gap_io_read_pos_component_value — a READ's POS= specifier whose VALUE is a
! derived-type COMPONENT must keep the whole component designator.
!
! 判别轴 = POS= 的值是**组件指定符** `r%ipos`(而不是普通整型变量)。
! 生成端曾只保留基名、把组件名当位置格式变量塞进 read 的第二个实参:
!     f2c::read(u, ipos).pos(r).iostat(st), x
! ⇒ error: 'ipos' was not declared in this scope。
! 普通整型变量作 POS= 值一路正确 (`f2c::read(u).unformatted().pos(p)`)
! ⇒ 对照臂已存在, 本案例只测"值是组件"这一轴。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 PASS, 退出码 0)
! alforce:   FAIL (BUILD_FAIL — read(u, ipos).pos(r): ipos 未声明)

module gap_readpos_m
  implicit none
  type :: reader_t
     integer :: ipos
  end type reader_t
contains
  subroutine check()
    type(reader_t) :: r
    integer :: u, st, p
    real :: x, y
    open(newunit=u, status='scratch', form='unformatted', access='stream')
    write(u) 1.0, 2.0
    ! 组件作 POS= 值: 必须发 pos(r.ipos), 从字节 1 读回第一个数
    r%ipos = 1
    read(unit=u, pos=r%ipos, iostat=st) x
    ! 对照臂: 普通整型变量作 POS= 值(今日已正确), 从字节 5 读回第二个数
    p = 5
    read(unit=u, pos=p, iostat=st) y
    close(u)
    if (x == 1.0 .and. y == 2.0) then
       print *, 'PASS'
    else
       print *, 'FAIL', x, y
    end if
  end subroutine check
end module gap_readpos_m

program gap_io_read_pos_component_value
  use gap_readpos_m
  implicit none
  call check()
end program gap_io_read_pos_component_value
