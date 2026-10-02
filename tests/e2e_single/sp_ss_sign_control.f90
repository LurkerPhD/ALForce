! SP/SS/S 编辑描述符的符号控制必须与 gfortran 一致。
!
! SP 让后续数值带正号, SS 关掉它, S 恢复默认。夹具覆盖三种以及交互(SP 后跟
! SS, 以及单独的 SS/S)。若实现把它们当普通字符丢掉, 输出会少掉正号。
!
! 原文还断言格式串里不出现 "SS"/"S " —— 那层由本对拍覆盖: 描述符若被丢弃,
! 打印结果必然不同(正号消失)。
      PROGRAM GAPSPSS
      INTEGER I
      REAL X
      I = 42
      X = 3.5
      WRITE(*,'(SP,I5,SS,I5)') I, I
      WRITE(*,'(SP,F8.2)') X
      WRITE(*,'(SS,F8.2)') X
      WRITE(*,'(S,I5)') I
      END
