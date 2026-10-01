! CODEGEN_CHECK
! USE, ONLY: 引入的 PARAMETER 不得被铸成隐式局部量。
!
! Round-25 audit, finding F1 (红). module_use_map 携带的是裸名字, 于是
! `USE kg, ONLY : NW`(NW 是 PARAMETER)不在使用方的 declared 集合里,
! ImplicitResolverPass 就给它铸一个隐式局部量:
!
!     void F2C_ABI_MODULE(kh, touch)() {
!         f2c_i4 nw = {0};          <- 遮蔽了模块的 PARAMETER
!         f2c::write(6), 3;
!     }
!
! 而定义模块正确地发射了文件作用域常量 (constexpr f2c_i4 nw = 3;)。于是同一个
! 程序里有两个 nw, 内层在它活着的范围内胜出。
!
! 断言不带宽度: 声明是 `INTEGER, PARAMETER`(默认 kind), i8 构建下会成为
! f2c_i8 —— 钉 f2c_i4 会让本文件只在 i4 下成立。所以正反两条都写成与类型名
! 无关的形式("nw = 3" 是常量值, "nw = {0}" 是隐式局部量的初值形态)。
!
! 两个模块放在**同一个源文件**里: 断言是文件级的, 而合并后常量与引用仍落在
! 同一份生成物内(实测 f2c::write(6), nw —— 引用**没有**被折叠, 所以这里的
! 遮蔽是活代码, 比原测试记录的形态更强)。
! CHECK: HAS nw = 3
! CHECK: NOT nw = {0}
      MODULE KG
      INTEGER, PARAMETER :: NW = 3
      END MODULE KG

      MODULE KH
      USE KG, ONLY : NW
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE TOUCH
      WRITE(*,*) NW
      END SUBROUTINE TOUCH
      END MODULE KH
