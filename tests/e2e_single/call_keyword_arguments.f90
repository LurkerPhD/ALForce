! CALL 的关键字实参必须按**哑元名**匹配, 不是按位置。
!
! Round-25 audit, finding F5 (红)。parse_call 对每个实参跑 parse_expression(),
! 于是 `C=3` 变成 BinaryOp("=", C, 3) 按位置追加, 关键字从未被记录 ——
! Call 没有关键字通道。实测(用 module 过程, 因为关键字只能这么用):
!
!     CALL SHOW(1, C=3, B=2)      ! SUBROUTINE SHOW(A, B, C)
!     gfortran  : 1 2 3
!     generated : 1 3 2
!
! 值是**被交换**的, 所以这是静默错答而非丢失。语料零覆盖(MYSTRAN/NASTRAN-95
! 都不用关键字实参), 所以只能建程序与 gfortran 对拍。
!
! Round-26 audit R26-1: 关键字**不得跳过**未绑定的哑元 —— 被跳过的中间哑元是
! OPTIONAL, 它的 ABI 槽位必须**留在原位**为 nullptr。round-25 的解析器看到空档
! 就丢掉关键字绑定(正确地拒绝压缩), 但调用仍把关键字的值留在它的位置槽里 ——
! `CALL SHOW(1, 2, D=4)` 发出 show(1, 2, 4, nullptr): 4 绑到 C, 必需的 D 拿到
! nullptr。实测 exit 139(SIGSEGV), 而 gfortran 打印 A=1 B=2 Cpr=F D=4。
!
! 三段合成一个程序: 三个 MODULE 各提供一个被调过程, 一个 PROGRAM 依次调用。
! 形态(PROG / MIXED / OPT_SKIP)逐字保留 —— 合并只改容器, 不改被判别的东西。
      MODULE MK
      CONTAINS
      SUBROUTINE SHOW(A, B, C)
      INTEGER A, B, C
      WRITE(*,*) A, B, C
      END SUBROUTINE SHOW
      END MODULE MK

      MODULE MKM
      CONTAINS
      SUBROUTINE SHOW2(A, B, C, D)
      INTEGER A, B, C, D
      WRITE(*,*) A, B, C, D
      END SUBROUTINE SHOW2
      END MODULE MKM

      MODULE MKO
      CONTAINS
      SUBROUTINE SHOWO(A, B, C, D)
      INTEGER, INTENT(IN) :: A, B, D
      INTEGER, OPTIONAL, INTENT(IN) :: C
      WRITE(*,'("A=",I0," B=",I0," Cpr=",L1," D=",I0)') A, B, PRESENT(C), D
      END SUBROUTINE SHOWO
      END MODULE MKO

      PROGRAM GAPKW
      USE MK
      USE MKM
      USE MKO
      WRITE(*,'("--kw")')
      CALL SHOW(1, C=3, B=2)
      WRITE(*,'("--mix")')
      CALL SHOW2(1, D=4, B=2, C=3)
      WRITE(*,'("--optskip")')
      CALL SHOWO(1, 2, D=4)
      END
