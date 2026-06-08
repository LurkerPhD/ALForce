        program array_example
        implicit none
        integer N
        parameter (N = 5)
        integer :: numbers(N)

        numbers(1) = 10
        numbers(2) = 20
        numbers(3) = 30
        numbers(4) = 40
        numbers(5) = 50

        print *, "原始数组:"
        print *, numbers
        
        call process_array(numbers, N)
        
        print *, "修改后的数组:"
        print *, numbers
        
        stop
        end
        
        subroutine process_array(arr, size)
        implicit none
        integer :: size  ! 数组大小
        integer :: arr(size)  ! 接收传递的数组
        integer :: i
        
        do 10 i = 1, size
            arr(i) = arr(i) * 2  
10    continue
        
        return
        end
