! gap_array_element_subscripts_are_fortran_form_variant.f90
!
! 判别变体, 目标: 钉住 codegen_check
! tests/codegen_check/array_element_subscripts_are_fortran_form.f 里 CG_SUB
! 那个形状的**行为**, 因为那份 codegen_check 只能钉**文本**。
!
! 形状相同: 假定大小 CHARACTER 数组哑元的**元素子串**作实参 ——
!   CG_SUB  的 `DO I = 1, 2 / CALL CG_FOO(STRINGS(I)(2:2))`
!   这里     `CALL FILLR(STRS(1)(2:))` / `CALL FILLR(STRS(2)(3:6))`
!            / `DO I = 1, 2 / CALL FILLR(STRS(I+2)(4:6), L(I+2))`
!            (最后这条的元素下标是运行期表达式, 与 CG_SUB 同形)
!
! 【为什么必须有一条行为测试】
! 那份 codegen_check 断言生成文本里出现 `strings(i)(2)`。这个文本在
! "取子串首字符地址"的旧形态下成立, 而在"按引用交出运行时子串区段"的
! 形态下不成立 —— 于是它红。可**红的只是文本**, 行为一直是对的。只盯着
! 那条断言, 最省事的做法是把子串实参改回取址, 让文本重新出现; 那就是
! 代理修法, 而且在开上界子串上**根本编不过** (hi 未知 -> 取不到长度 ->
! 退回临时拷贝 -> 之后连 const 传染都躲不开)。
!
! 【判别轴: 两条文本完全看不见的事实】
!   * 写入必须落回**父对象的那个元素**。FILLR 是 INTENT(INOUT), 临时拷贝
!     在调用结束即销毁 -> S(1) 保持 'Abcdefgh' 而不是 'AZZ     '。
!   * 隐藏长度必须是**子串自己的** LEN, 且对开上界是**运行时值**:
!     LEN(STRS(1)(2:)) = 7 (元素长度 8 减去 1), LEN(STRS(2)(3:6)) = 4。
!     交出父对象长度的修法在这里失败。
!   * 元素下标本身是**运行期表达式**: `STRS(I+2)` 走两轮 (I=1->S3, I=2->S4),
!     与 CG_SUB 的 `STRINGS(I)(2:2)` 同形。把下标折成常量、只认字面下标、或
!     每轮都取第一个元素, S(3)/S(4) 必有一错。
!
! 【已知的代理修法, 都会在这里失败】
!   * 恢复 `&strs(i)(lo)` (本次红的文本所要求的形态) -> 开上界那一路退回
!     临时拷贝, 写入丢失; 且 const 传染下 `_f2c_cat_1.data()` 是
!     `const void*`, 直接 BUILD_FAIL。
!   * 只对定界子串 (有 hi) 做特判 -> S(1) 与 L1 恒错。
!   * 把元素下标折成常量 / 只认字面下标 -> S(3) 或 S(4) 恒错。
!   * 交出父对象的长度 -> L1/L2 恒错。
!
! Fortran: PASS(4 配置编译运行, 自检打印 PASS)
! alforce: 同样的实参形状在"取址"形态下编不过(BUILD_FAIL), 在"按引用交出
!   运行时段"形态下 4 配置全 PASS。
      PROGRAM GAP_ARR_ELEM_SUBSTR_VARIANT
      IMPLICIT NONE
      CHARACTER(LEN=8) :: S(4)
      INTEGER :: L(4), OK
      S(1) = 'Abcdefgh'
      S(2) = 'ijklmnop'
      S(3) = 'QRSTUVWX'
      S(4) = '12345678'
      L(1) = 0
      L(2) = 0
      L(3) = 0
      L(4) = 0
      CALL DRIVE(S, L)
      OK = 0
      IF (S(1) == 'AZZ     ') OK = OK + 1
      IF (S(2) == 'ijZZ  op') OK = OK + 1
      IF (L(1) == 7) OK = OK + 1
      IF (L(2) == 4) OK = OK + 1
      IF (S(3) == 'QRSZZ WX') OK = OK + 1
      IF (L(3) == 3) OK = OK + 1
      IF (S(4) == '123ZZ 78') OK = OK + 1
      IF (L(4) == 3) OK = OK + 1
      IF (OK == 8) THEN
         WRITE(*,'(A)') 'PASS: element substring actual is by reference'
      ELSE
         WRITE(*,'(A,I0)') 'FAIL ok=', OK
         WRITE(*,'(A,A)') ' S1=[', S(1)
         WRITE(*,'(A,A)') ' S2=[', S(2)
         WRITE(*,'(A,A)') ' S3=[', S(3)
         WRITE(*,'(A,A)') ' S4=[', S(4)
         WRITE(*,'(A,I0,A,I0,A,I0,A,I0)') ' L=', L(1), L(2), L(3), L(4)
      END IF
      END

      SUBROUTINE DRIVE(STRS, L)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(INOUT) :: STRS(*)
      INTEGER, INTENT(OUT) :: L(*)
      INTEGER I
      CALL FILLR(STRS(1)(2:), L(1))
      CALL FILLR(STRS(2)(3:6), L(2))
      DO I = 1, 2
        CALL FILLR(STRS(I+2)(4:6), L(I+2))
      END DO
      END

      SUBROUTINE FILLR(S, L)
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(INOUT) :: S
      INTEGER, INTENT(OUT) :: L
      L = LEN(S)
      S = 'ZZ'
      END
