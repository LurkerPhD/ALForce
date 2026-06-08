        PROGRAM main

        integer :: a_test
        integer, target :: b_test
        character*100, target :: output_string_test
        CHARACTER(kIND = 1, lEN=5), TARGET, allocatable :: STR_test1
        CHARACTER(lEN=5, kIND = 1) :: STR_test2
        CHARACTER(kIND = 1, lEN=68) STR_test3
        CHARACTER*5 STR1 ! 没问题
        CHARACTER STR2*5 ! 没问题
        CHARACTER*66 STR22*5 ! 没问题
        CHARACTER(lEN=5) STR3 ! 出问题
        CHARACTER(5) STR4 ! 出问题

        STR1 = ' ' ! 没问题
        WRITE(*,*) STR1
        STR1 = 'HELLO'
        WRITE(*,*) STR1
        STR1 = 'worlder'
        WRITE(*,*) STR1
        STR1 = 'word'
        WRITE(*,*) STR1

        STR2 = ' ' ! 没问题
        WRITE(*,*) STR2
        STR2 = 'HELLO'
        WRITE(*,*) STR2
        STR2 = 'worlder'
        WRITE(*,*) STR2
        STR2 = 'Word'
        WRITE(*,*) STR2
        WRITE(*,*) 'the len of STR2 is', len(STR2)

        STR22 = ' ' ! 没问题
        WRITE(*,*) STR22
        STR22 = 'HELLO'
        WRITE(*,*) STR22
        STR22 = 'worlder'
        WRITE(*,*) STR22
        STR22 = 'wOrd'
        WRITE(*,*) STR22
        WRITE(*,*) 'the len of STR22 is', len(STR22)

        STR3 = ' ' ! 这里转成cpp会出问题，STR会被定义为单字节变量
        WRITE(*,*) STR3
        STR3 = 'HELLO'
        WRITE(*,*) STR3
        STR3 = 'worlder'
        WRITE(*,*) STR3
        STR3 = 'worD'
        WRITE(*,*) STR3

        STR4 = ' ' ! 这里转成cpp会出问题，STR会被定义为单字节变量
        WRITE(*,*) STR4
        STR4 = 'HELLO'
        WRITE(*,*) STR4
        STR4 = 'worlder'
        WRITE(*,*) STR4
        STR4 = 'woRd'
        WRITE(*,*) STR4

      END
