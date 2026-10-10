C 调用方用**属性**形式声明 EXTERNAL(`LOGICAL, EXTERNAL :: SISNANY`), 并且
C 在同名的模块过程与顶层过程**结果不同**时, 运行结果才看得出它绑给了谁。
C 这里顶层返回 .FALSE.、模块过程返回 .TRUE. —— 与语料 `x .ne. x` 形状不同的
C 只是这两个常量的取值, 被钉的性质(属性形式的声明与语句形式同效)没有变。
      PROGRAM PATTR
      LOGICAL, EXTERNAL :: SISNANY
      REAL V
      LOGICAL R
      V = 1.0
      R = SISNANY( V )
      WRITE(*,'(L2)') R
      END
