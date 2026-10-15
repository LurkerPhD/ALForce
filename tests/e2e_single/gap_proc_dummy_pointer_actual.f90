! gap_proc_dummy_pointer_actual.f90
!   通过 `procedure(iface)` 哑元调用时，接口的【POINTER 哑元】被按错的对象关联：
!   调用点传了 target_object（被指对象），而被调过程按自己的声明把该哑元还原成
!   descriptor（f2c::scalar_ptr<T>&），于是 callee 把【对象本身】当成描述符读，
!   随即解引用垃圾指针 → SIGSEGV（json-fortran 56 例中 55 例运行期崩溃）。
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90:9809   procedure(json_traverse_callback_func) :: traverse_callback
!   src/json_value_module.F90:9830   call traverse_callback(json,p,finished)
!   src/json_value_module.F90:983   abstract interface 的 json_traverse_callback_func
!                                   里有 `type(json_value),pointer,intent(in) :: p`
!   gdb jf_test_01:
!     #0 __json_value_module_MOD_json_get_path()   cmpq $0x0,0x8(%rax), rax = 0
!     #1 print_json_variable  ← 回调
!     #2 json_traverse        ← 回调经过程哑元被调用
!   生成 json_value_module.cpp（修复前）:
!     (*reinterpret_cast<void(*)(void*,void*,void*)>(_p_traverse_callback))(
!          &json, f2c::target_object(p), &finished);      ← 传了被指对象
!   而回调自己的定义（test/jf_test_01.cpp）把哑元还原成
!     f2c::scalar_ptr<json_value>& p = *static_cast<...>(_p_p);   ← 期望描述符地址
!
! 语义权威: F2018 15.5.2.4 —— 描述符实参交出【哪个】对象由【哑元】的声明决定，
!   与实参无关（runtime/f2c_scalar_ptr.h 与 runtime/common.h 的
!   descriptor_object / target_object 注释；gfortran -fdump-tree-original 的
!   `descd(&l)` 对 ALLOCATABLE 哑元、`plain(l)` 对其它哑元）。被调过程是
!   `procedure(iface)` 哑元时，它的哑元声明就是接口体（F2018 15.4.3），所以
!   接口体里 `type(t),pointer` 的声明必须让调用点按“描述符”关联。
!
! 对照（本案例内含，今天已正确）:
!   * show_direct：直接调用、哑元同为 POINTER ⇒ descriptor_object 路径（正确）。
!   * 回调哑元列表里【非 POINTER 的整数哑元 n】在前 ⇒ 位置对齐也被覆盖：
!     把“所有实参都当描述符”会在 n 处编译失败，把位置算错会读到 n 的值而不是 p%val。
!
! Fortran:   通过（gfortran 编译 + 运行 exit 0，stdout 有 PASS 自检）
! alforce:   修复前 SIGSEGV（跑出 'direct: 1 -> 42' 后 exit 139，回调读到的
!             p%val 取不到 42/99，自检不打 PASS）

module gap_pdpa_mod
  implicit none

  type :: t
     integer :: val = 0
  end type t

  abstract interface
     subroutine trav_iface(n, p, finished)
       import :: t
       implicit none
       integer, intent(in) :: n
       type(t), pointer, intent(in) :: p
       logical, intent(out) :: finished
     end subroutine trav_iface
  end interface

contains

  ! 经过程哑元调用：接口 trav_iface 的 p 是 POINTER 哑元 ⇒ 必须传描述符。
  subroutine do_traverse(n, p, f)
    integer, intent(in) :: n
    type(t), pointer, intent(in) :: p
    procedure(trav_iface) :: f
    logical :: finished

    finished = .false.
    call f(n, p, finished)
    if (.not. finished) print '(A)', 'FAIL: callback did not run'
  end subroutine do_traverse

  ! 对照：直接调用，哑元同样是 POINTER（调用点今天已按描述符关联）。
  subroutine show_direct(n, p)
    integer, intent(in) :: n
    type(t), pointer, intent(in) :: p

    print '(A,I0,A,I0)', 'direct: ', n, ' -> ', p%val
  end subroutine show_direct

end module gap_pdpa_mod

program gap_pdpa_prog
  use gap_pdpa_mod
  implicit none

  type(t), pointer :: pt
  type(t), target  :: obj
  integer :: got, nbad

  nbad = 0
  got = -1

  allocate(pt)
  pt%val = 42

  ! 对照：直接调用（今天已正确，绿色基线）
  call show_direct(1, pt)

  ! 本案例：经过程哑元调用；回调按 p%val 读指针目标
  call do_traverse(7, pt, cb)
  if (got /= 42) then
     print '(A,I0)', 'FAIL: callback read (want 42) ', got
     nbad = nbad + 1
  end if

  ! 指针改指向另一个对象：回调必须读到【当前】目标的值
  obj%val = 99
  pt => obj
  call do_traverse(8, pt, cb)
  if (got /= 99) then
     print '(A,I0)', 'FAIL: callback read (want 99) ', got
     nbad = nbad + 1
  end if

  if (nbad == 0) then
     print '(A)', 'PASS: pointer dummy read through a procedure dummy'
  else
     print '(A,I0)', 'FAIL: bad checks ', nbad
     stop 1
  end if

contains

  subroutine cb(n, p, finished)
    integer, intent(in) :: n
    type(t), pointer, intent(in) :: p
    logical, intent(out) :: finished

    got = p%val                       ! 宿主关联：写回程序自己的 got
    print '(A,I0,A,I0)', 'callback: ', n, ' -> ', got
    finished = .true.
  end subroutine cb

end program gap_pdpa_prog
