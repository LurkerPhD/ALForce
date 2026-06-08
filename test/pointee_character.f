        PROGRAM EXAMPLE
            character*32 test
            character*32 BUF(5)
            POINTER (ptest,test(*))

            ptest = LOC(BUF)
            test(1) = 'TEST__1'
            test(2) = 'TEST__2'
            test(3) = 'TEST__3'

            print *, "数组test的原始值："
            print *, "test(1) = ", test(1)
            print *, "test(2) = ", test(2)
            print *, "test(3) = ", test(3)

            BUF(1) = "NEW_1"
            BUF(2) = "NEW_2"
            BUF(3) = "NEW_3"

            print *, "数组test的新数据："
            print *, "test(1) = ", test(1)
            print *, "test(2) = ", test(2)
            print *, "test(3) = ", test(3)
        END