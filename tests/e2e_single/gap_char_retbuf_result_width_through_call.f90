! gap_char_retbuf_result_width_through_call — a CHARACTER*(*) function's
! hidden result buffer must be sized by the CALL SITE even when a LEN leaf of
! the callee's result length specifier binds an actual that is a
! CHARACTER-valued INTRINSIC over a USER CALL.
!
! Originating production failure:
!   corpus 016-json-fortran, stems test/jf_test_01.F90 / test/jf_test_02.F90,
!   state F2C_FAIL, g++ error at build time:
!       test/jf_test_02.cpp:313: error: '_f2c_retbuf_ucs4_join_default' was
!           not declared in this scope; did you mean
!           '_f2c_retbuf_ucs4_join_default_0'?
!   source: json-fortran/test/jf_test_02.F90:212
!       write(error_unit,'(A)') 'writing file '//trim(dir//filename2)//'...'
!   where `//` is the module's `interface operator(//)`, mapped to
!   json_string_utilities.F90:852
!       pure function ucs4_join_default(ucs4_str,def_str) result(res)
!         character(kind=CK,len=(len(ucs4_str)+len(def_str))) :: res
!
! Semantic authority: the width of a CHARACTER function's hidden result
!   buffer is the RESULT declaration's length specifier (F2018 7.5.2), an
!   expression in the CALLEE's scope whose only non-constant leaves are the
!   callee's own dummies.  `CharLenPass` publishes that specifier
!   (`char_return_len_specs`); the CALL SITE renders it against the actuals
!   this call binds (`expr_hir._rewrite_len_spec`).  A leaf `LEN(dummy)`
!   whose actual is `TRIM(<user call>)` is answerable only from the VALUE
!   that actual produces — a run-time fact — so the call site must
!   MATERIALIZE that actual once and ask its width there, instead of
!   declining and emitting an undeclared bare `_f2c_retbuf_<fn>`.
!
! 判别轴 = 结果长度说明符的 `LEN(dummy)` 叶子, 其绑定实参是一个
!   **以用户过程调用为实参的 CHARACTER 内建** (`trim(echo(dir//fn))`).
!   只有内建的实参含用户调用时才拒绝 —— `trim(dir//fn)`(纯名字拼接) 走静态
!   宽度, 今天就是对的; `trim(echo(dir//fn))` 走不到值的 `.size()`, 于是回退
!   到裸名。同一个实参的两个消费者 (隐藏长度实参与结果宽度) 必须拿到同一个
!   已物化的值, 且该调用只能求值一次。
!
! 控制臂 (control arm): 第 1 条 `call check` 的叶子绑定 `trim(dir//fn)` ——
!   内建实参只含名字, 今天即正确; 它证明修复不是"一律不回答宽度"。
!
! Fortran:  PASS (gfortran: compiles, prints the line and PASS twice, exit 0)
! alforce:  FAIL (generated C++ does not compile —
!                 error: '_f2c_retbuf_join2' was not declared in this scope;
!                 did you mean '_f2c_retbuf_join2_0'?)

module gap_crrw_m
  implicit none
contains

  ! A USER procedure call whose own result width is a specification
  ! expression (len(s)), so its hidden result buffer is materialized by the
  ! caller — the value the enclosing intrinsic's LEN must be asked about.
  pure function echo(s) result(r)
    character(len=*), intent(in) :: s
    character(len=len(s)) :: r
    r = s
  end function echo

  ! The outer call whose result width crosses that procedure call node.
  pure function join2(a, b) result(r)
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)) :: r
    r = a // b
  end function join2

  ! The self-check: the value printed is the one the failing call site
  ! materialized, so a wrong width shows up as FAIL rather than only as a
  ! character-level difference.
  subroutine check(got, want)
    character(len=*), intent(in) :: got, want
    write(*,'(A)') trim(got)
    if (trim(got) == trim(want)) then
       print '(A)', 'PASS'
    else
       print '(A)', 'FAIL'
    end if
  end subroutine check

end module gap_crrw_m

program gap_char_retbuf_result_width_through_call
  use gap_crrw_m
  implicit none
  character(len=*), parameter :: dir  = 'out/expected/'
  character(len=*), parameter :: fn   = 'case.json'
  character(len=*), parameter :: want = 'file out/expected/case.json'

  ! control arm: the LEN leaf binds an intrinsic over NAMES only
  call check(join2('file ', trim(dir//fn)), want)

  ! the case: the leaf binds TRIM over the result of a USER CALL
  call check(join2('file ', trim(echo(dir//fn))), want)

end program gap_char_retbuf_result_width_through_call
