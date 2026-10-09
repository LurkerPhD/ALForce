! gap_preproc_inactive_branch_procedure_variant.F90
!
! 判别变体 (discriminating variant) of gap_preproc_inactive_branch_procedure.F90.
!
! 基线只钉住一件事: 非活动分支里的过程被转换后其局部名悬空, 于是
! H007/H008 让整个文件不产出 .cpp。但基线**区分不出**两种修法 —— 因为
! 那个死过程从不被调用, 它在生成的 C++ 里是死代码, 印出的 stdout 两法相同:
!
!   (A) 权威修法: 非活动分支里的过程**不属于本次构建的程序**, 不进 HIR,
!       因而不会被发射 (与 dead-branch COMMON 不参与布局同一条规则);
!   (B) 代理修法: 照旧转换并发射它, 只是把它的局部声明补进作用域符号表
!       (等于把 H007/H008 消掉, 症状没了, 单元仍然在)。
!
! 本变体把死分支的过程做成与活动分支**同名**: 条件编译的正当用法正是
! "同一过程的两套实现", gfortran 只编活动的那一套, 于是构建出来恰好一个
! work。若修法是 (B), 死的那套同样被发射 ⇒ 同一作用域里两个同名 lambda
! (C++: redefinition of 'work') ⇒ 编译失败; 修法是 (A) 则只有一个 ⇒ 通过。
!
! 判别轴 = 死分支里的过程**是否进入生成的 C++**, 而不是它的声明是否被补录。
! 只补录声明、不放宽 H008 的代理修法在本变体上必然失败。
!
! Fortran:   通过 (gfortran: 只编 #else 那一套 work, 输出 "...: ok", exit 0)
! alforce:   失败 (两个同名 lambda -> C++ 重定义)

program gap_preproc_inactive_branch_procedure_variant
  implicit none

  integer :: n

  n = 0
  call work(n)
  if (n /= 1) then
     write(*, '(A)') 'gap_preproc_inactive_branch_procedure_variant: FAILED'
     stop 1
  end if
  write(*, '(A)') 'gap_preproc_inactive_branch_procedure_variant: ok'

contains

  ! REAL128 未定义 -> 本构建只编译 #else 的 work。上面那个 #ifdef 块里
  ! 的 work 与它同名, 正是"同一过程的另一套实现"。
#ifdef REAL128
  subroutine work(nn)
    integer, intent(out) :: nn
    real :: tmp
    tmp = 999.0
    nn = int(tmp)
  end subroutine work
#else
  subroutine work(nn)
    integer, intent(out) :: nn
    nn = 1
  end subroutine work
#endif

end program gap_preproc_inactive_branch_procedure_variant
