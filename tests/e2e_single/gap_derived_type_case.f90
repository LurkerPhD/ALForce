! gap_derived_type_case — derived type 名含大写字母时 struct 定义名与引用名大小写不一致
! Source: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03 (TYPE EIG_PARAMS_TYPE)
! Prod cycle: EMG1/ELMDAT1   Failure: BUILD_FAIL
!
! Root cause: ast_to_hir 把 derived type 定义名 lower() 成小写（struct eig_params_type），
! 而 type_mapping 把 TYPE(XXX) 引用名原样保留（extern EIG_PARAMS_TYPE），
! 两者大小写不一致 → 生成的 C++ 中 struct 名与引用名对不上，g++ 报
! "does not name a type"。Fortran 大小写不敏感，任何含大写字母的 type 名都会触发。
!
! Fortran:  通过 (编译并运行, 自检输出)
! deepf2c:  FAIL (build: 'MY_TYPE' does not name a type)

module mod_ty
  implicit none

  type :: MY_TYPE
    integer :: a
    real    :: b
  end type MY_TYPE

end module mod_ty

program gap_derived_type_case
  use mod_ty
  implicit none

  type(MY_TYPE) :: v

  v%a = 42
  v%b = 3.5
  print *, v%a, v%b

end program gap_derived_type_case
