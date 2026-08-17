! gap_use_transitive_param_array_extent — PARAMETER 经 USE 传递后作为局部数组
! 显式形状上界，生成裸名引用无声明（MYSTRAN OFP3_ELFE_2D 场景）
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/OFP3_ELFE_2D.f90
!   USE MODEL_STUF, ONLY : ... METYPE ...          ! METYPE 经 MODEL_STUF 从 SCONTR 传递
!   INTEGER(LONG) :: NELREQ(METYPE)
!   INTEGER(LONG) :: NUM_PTS(METYPE)
!   DO I=1,METYPE
! Prod cycle: OFP3_ELFE_2D  Failure: BUILD_FAIL
!   OFP3_ELFE_2D.cpp: error: 'metype' was not declared in this scope; did you mean 'wctype'?
!   (static f2c::arr<f2c_i4> nelreq(metype); / num_pts(metype))
!
! Root cause: METYPE 是 SCONTR 的 PARAMETER(=23)，经 MODEL_STUF 二级
! USE ... ONLY 传递。deepf2c 对"直接 USE 的 PARAMETER 作数组界"内联字面量
! （一级路径，见 gap_module_param_array_extent），但对"USE 传递的 PARAMETER"
! 在 -fno-automatic 下把局部数组提升为文件级 static 数组，其界引用裸名
! metype，而生成的 .cpp 不 include 声明 metype 的模块头（SCONTR.h）、
! .h 也不输出 extern 声明 → 'metype' was not declared。
!
! C NEEDS_FNO_AUTOMATIC 是复现关键：无该标记时数组留在函数内且 deepf2c
! 会生成函数内 `f2c_integer metype = {0};` 定义（编译可通过）；有该标记时
! 数组提升为文件级 static，界上裸名 metype 在文件作用域无声明 → BUILD_FAIL。
!
! Fortran: PASS (prints PASS)
! deepf2c: FAIL (build: 'metype' was not declared in this scope)
      SUBROUTINE FILL_ARR
      USE MOD_B, ONLY: METYPE
      IMPLICIT NONE
      INTEGER :: NELREQ(METYPE)
      INTEGER :: I
      DO I = 1, METYPE
         NELREQ(I) = I * 10
      ENDDO
      IF (NELREQ(METYPE) == 30) THEN
         WRITE(*,'(A)') 'PASS'
      ELSE
         WRITE(*,'(A)') 'FAIL'
      ENDIF
      RETURN
      END
