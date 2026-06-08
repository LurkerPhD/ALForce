      PROGRAM AdvanceExample
        IMPLICIT NONE
        INTEGER :: i

        ! 使用 ADVANCE='NO' 保持在当前行
        DO i = 1, 3
            WRITE(*, '(A)', ADVANCE='NO') 'Hello '
        END DO

        ! 这将输出在一行中
        WRITE(*, '(A)') 'world!'

        ! 使用默认 ADVANCE='YES' 自动换行
        DO i = 1, 3
            WRITE(*, '(A)') 'Goodbye'
        END DO
      END PROGRAM AdvanceExample
