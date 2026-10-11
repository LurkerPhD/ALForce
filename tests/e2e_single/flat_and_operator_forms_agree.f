! 静态形状哑元的「可读下标」必须算出与扁平下标相同的元素 —— 逐值对拍 gfortran.
!
! R29-2: MITC shell 族的 `B(6,48,4)` 按 `b(1,col,point)` 访问时, 变参
! `operator()` 每处都重算 `_lb[d]`/`_dims[d]` (gfortran 折成
! `(k-1)+(col-1)*6+(point-1)*36` 立即数). 现在静态形状哑元绑成 inline
! `f2c::farrs_view<T, E..., L...>`, 模板参数把偏移折成常量 —— 于是
! `b(1,col,point)` 既是可读写法也是免费写法.
!
! 判据是**算出来的元素**: 步长常量写错一样编得过, 只有值能分开
! (B(1,7,3) 的列主序偏移 = 0 + (7-1)*6 + (3-1)*288 = 612).
!
! 形态那半边 (声明携带 f2c::ext<...>、访问写 b(1,col,point)、运行期形状
! 保持 operator() 不折 .data()[]) 由 tests/codegen_check 承载 —— 那些是文本判据.
      PROGRAM FLATAGREE
      IMPLICIT NONE
      INTEGER N
      REAL*8 B(6,48,4), TENSOR(3,3), SCALAR, WORK(10)
      INTEGER POINT, COL, I, J, K
      DO K = 1, 4
        DO J = 1, 48
          DO I = 1, 6
            B(I,J,K) = 0.25D0 + (I-1) + (J-1)*6 + (K-1)*288
          ENDDO
        ENDDO
      ENDDO
      DO J = 1, 3
        DO I = 1, 3
          TENSOR(I,J) = 1.0D0 + (I-1) + (J-1)*3
        ENDDO
      ENDDO
      SCALAR = 2.0D0
      POINT = 3
      COL = 7
      N = 10
      CALL ADDT(B, POINT, COL, SCALAR, TENSOR, N, WORK)
      WRITE(*,'(2F14.6)') B(1,7,3), WORK(7)
      END

      SUBROUTINE ADDT(B, POINT, COL, SCALAR, TENSOR, N, WORK)
      IMPLICIT NONE
      INTEGER N
      REAL*8, INTENT(INOUT) :: B(6,48,4)
      REAL*8, INTENT(IN)    :: TENSOR(3,3)
      REAL*8, INTENT(IN)    :: SCALAR
      REAL*8                :: WORK(N)
      INTEGER, INTENT(IN)   :: POINT, COL
      B(1,COL,POINT) = B(1,COL,POINT) + SCALAR*TENSOR(1,1)
      B(2,COL,POINT) = B(2,COL,POINT) + SCALAR*TENSOR(2,2)
      B(3,COL,POINT) = B(3,COL,POINT) + SCALAR*TENSOR(3,3)
      WORK(COL) = B(1,COL,POINT)
      END
