        program trim_example
            implicit none
            
            character*20 original_string, trimmed_string

            original_string = '  Hello, World      '
            
            ! 输出原始字符串和去除空格后的字符串
            write(*, *)'Original string:'//original_string//'end'
            trimmed_string = trim(original_string)
            write(*, *)'Trimmed  string:'//trimmed_string//'end'
            write(*, *)'Trimmed  string:'//trim(original_string)//'end'
            write(*, *)'Original string:'//original_string//'end'
                    
        end program trim_example
