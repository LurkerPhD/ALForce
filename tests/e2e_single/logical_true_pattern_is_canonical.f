C  LOGICAL 的 .TRUE. 只能有一种表示 —— 否则 .EQV. 会判错。
C
C  来源: src/runtime/common.h 的 f2c_l4 内部真值分裂(2026-09-22 实测)。
C
C  缺陷: .TRUE. 有两条构造路径,产出两个不同的位模式 ——
C      A = .TRUE.        →  c++  `a = true`              (经 bool→int32_t, val =  1)
C      B = X .AND. Y     →  c++  `b = x && y`            (运算符,          val = -1)
C  而 f2c_l4 的 operator== 比的是**原始 val**,不是真值。于是同为 .TRUE. 的
C  A 与 B 判为不等 —— Fortran 语义下这是错的。
C
C  gfortran/ifort 的真相(两台编译器都实测):
C      gfortran 13.3 : .TRUE. = 0x00000001
C      ifort 2021.4  : .TRUE. = 0xFFFFFFFF
C  两者 .FALSE. 都是 0,且都以「非零即真」判真。所以规范值**按编译器不同**,
C  由 ABI 层给出(F2C_LOGICAL_TRUE_4/8 in abi_mangle.h),运行库的每个运算符
C  与发射的字面量都取自它 —— 两个 .TRUE. 才必然是同一个对象。
C
C  既有测试为何没抓到: logical_eqv_neqv.f90 的 `(a .or. b) .neqv. (a .and. b)`
C  里 b = .FALSE.,所以 `a .and. b` 产出 0,两个操作数**从来不是同为 .TRUE.**
C  的情形。本用例专门补上这一格。
C
C  Fortran:    A EQV B = T   (gfortran/ifort 皆然)
C  deepf2c(修前): A EQV B = F   ← 错
      PROGRAM P
      LOGICAL A, B, X, Y
      X = .TRUE.
      Y = .TRUE.
C     路径一:字面量赋值
      A = .TRUE.
C     路径二:运行库运算符
      B = X .AND. Y
      WRITE(*,*) 'A EQV B   =', A .EQV. B
      WRITE(*,*) 'A NEQV B  =', A .NEQV. B
      WRITE(*,*) 'B EQV B   =', B .EQV. B
      WRITE(*,*) 'AND EQV T =', (X .AND. Y) .EQV. .TRUE.
      WRITE(*,*) 'NOTF EQV T=', (.NOT. .FALSE.) .EQV. .TRUE.
      WRITE(*,*) 'T EQV T   =', .TRUE. .EQV. .TRUE.
      WRITE(*,*) 'T NEQV F  =', .TRUE. .NEQV. .FALSE.
      END
