      PROGRAM STRING_CONCAT
      IMPLICIT NONE

      integer idlen
      parameter (idlen = 20)
      CHARACTER*(idlen) :: A, B, C, D, E
      CHARACTER ADD
      integer            j1

C === 基本初始化 ===
      A = 'Hello'
      B = 'World'
      C = 'AA'
      j1 = 10

C === 1. 字符串常量 + 字符串变量 ===
      D = 'Hi ' // A
      WRITE(*,*) 'D =', '"' // D // '"'

C === 2. 字符串变量 + 字符串变量 ===
      D = A // B
      WRITE(*,*) 'A // B =', '"' // D // '"'

C === 3. 字符串常量 + 字符串常量 ===
      D = 'Open' // 'AI'
      WRITE(*,*) '"Open" // "AI" =', '"' // D // '"'

C === 4. 字符串变量 + 字符串常量 ===
        D = A // 'Hi'
        WRITE(*,*) 'D =', '"' // D // '"'

C === 5. 三个及以上字符串拼接 ===
      D = 'This' // ' is' // ' Fortran'
      WRITE(*,*) 'Three parts =', '"' // D // '"'

C === 6. 三个及以上字符串拼接 ===
        D = A // B // C
        WRITE(*,*) 'Three parts =', '"' // D // '"'

C === 7. 子串拼接 ===
      D = A(1:2) // B(1:3)   ! "HeWor"
      WRITE(*,*) 'Substring concat =', '"' // D // '"'

C === 8. 拼接到原变量 ===
      A = 'AA' // A
      WRITE(*,*) 'A = "AA" // A ->', '"' // A // '"'

C === 9. 拼接多次到同一个变量 ===
      E = 'Start'
      E = E // '_Middle'
      E = E // '_End'
      WRITE(*,*) 'Chained =', '"' // E // '"'


C === 基本初始化 ===
        A = 'Hello'
        B = 'World'
        C = 'AA'
        ADD = '/'

C === 10 . 字面量 + 自己 + 字面量 ===
        A = 'Hi' // A // 'Hi'
        WRITE(*,*) 'A =', '"' // A // '"'

C === 11 . 字面量 + 字符串变量 + 字面量 ===
        A = 'Hi' // B // 'Hi'
        WRITE(*,*) 'A =', '"' // A // '"'

C === 12 . 字面量 + 字面量 + 自己 ===
        A = 'Hi' // 'Hi' // A
        WRITE(*,*) 'A =', '"' // A // '"'
        
C === 13 . 字面量 + 字面量 + 字符串变量 ===
        A = 'Hi' // 'Hi' // C
        WRITE(*,*) 'A =', '"' // A // '"'

C === 14 . 自己 + 字面量 + 字面量 ===
        A = A // 'Hi' // 'Hi'
        WRITE(*,*) 'A =', '"' // A // '"'

C === 15 . 自己 + 字符串变量 + 字符串变量 ===
        A = A // B // C
        WRITE(*,*) 'A =', '"' // A // '"'

C === 16 . 字符串变量 + 字面量 + 字面量 ===
        A = B // 'Hi' // 'Hi'
        WRITE(*,*) 'A =', '"' // A // '"'

C === 基本初始化 ===
        A = 'Hello'

        call FUNC(A)

      END PROGRAM STRING_CONCAT

      subroutine FUNC(A)

        integer idlen
        parameter (idlen = 20)
        CHARACTER*(idlen) :: A, B
        CHARACTER ADD
        integer            j1
        common/marc_jobpath/  B

C === 基本初始化 ===
        B = 'World'
        ADD = '/'
        j1 = 5
C === 16 . 字符串变量 + 字符串变量 + 自己 ===
        A = B(:j1) // ADD // A
        WRITE(*,*) ' IN FUNC -> A =', '"' // A // '"'

        end