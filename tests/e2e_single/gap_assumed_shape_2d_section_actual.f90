! gap_assumed_shape_2d_section_actual — a section of an ASSUMED-SHAPE (rank-2)
! array dummy passed as an actual must pack the section into a contiguous
! temporary (copy-in), exactly as a section of an owning array does.
!
! 判别轴 = 段 `val(:,i)` 的基对象是**假定形状哑元**(原生描述符
! `f2c::fortran_array<T,2>`), 不是 owning 的 `f2c::arr<T,2>`。生成端曾把哑元
! 段当成 owning 段: (1) 用 owning 的标签 `f2c::sec::all` 渲染 elided bound,
! descriptor 的 `operator()` 不接受 ⇒ 编不过; (2) 即便编过, 段视图(无 `data()`)
! 没有 `.to_arr()` 物化, 被调方按裸缓冲读 ⇒ 数据是坏的(`***`/`0.0`)。
!
! 断言只看**送达的值**, 不用 `(A,F0.1)` 格式化输出 —— 它的前导空白是与本族
! 无关的另一问题, 会掩盖本族的判据。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — no match for call to (fortran_array<float,2>)
!                       (all_bound&, f2c_i4&))

module mcols
  implicit none
contains

  ! Rank-1 assumed-shape sink: accumulates the column it received.
  subroutine take(v, n, acc)
    integer, intent(in) :: n
    real, intent(in)    :: v(n)
    real, intent(out)   :: acc
    integer :: k
    acc = 0.0
    do k = 1, n
       acc = acc + v(k) * real(k)
    end do
  end subroutine take

  ! The dummy is assumed-shape (rank 2).  A section of it is passed as an
  ! actual: val(:,i).  In C++ the dummy is a descriptor (fortran_array<T,2>).
  subroutine from_dummy(val, acc)
    real, intent(in)    :: val(:,:)
    real, intent(out)   :: acc(:)
    integer :: i
    real    :: c
    do i = 1, size(val,2)
       call take(val(:,i), size(val,1), c)
       acc(i) = c
    end do
  end subroutine from_dummy

  ! Same operation, but on a plain local array (rank 2).  In C++ this is
  ! f2c::arr<T,2>, NOT a descriptor.
  subroutine from_local(acc)
    real, intent(out) :: acc(3)
    real :: loc(2,3)
    integer :: i
    real    :: c
    loc = reshape([1.0,2.0,3.0,4.0,5.0,6.0], [2,3])
    do i = 1, size(loc,2)
       call take(loc(:,i), size(loc,1), c)
       acc(i) = c
    end do
  end subroutine from_local

end module mcols

program gap_assumed_shape_2d_section_actual
  use mcols
  implicit none
  real, allocatable :: a(:,:)
  real :: acc(3), acc2(3)
  logical :: ok

  allocate(a(2,3))
  a = reshape([1.0,2.0,3.0,4.0,5.0,6.0], [2,3])

  call from_dummy(a, acc)      ! column i dot [1,2] = (2i-1)*1 + (2i)*2 = 6i-1
  call from_local(acc2)        ! same values: 5, 11, 17

  ok = all(abs(acc  - [5.0, 11.0, 17.0]) < 1.0e-6)
  ok = ok .and. all(abs(acc2 - [5.0, 11.0, 17.0]) < 1.0e-6)

  if (ok) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_assumed_shape_2d_section_actual
