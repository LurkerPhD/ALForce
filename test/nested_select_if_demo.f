        program grade_evaluator
            implicit none
            integer :: student_id, score, score1, attendance_days
            character(len=10) :: grade

            student_id = 1001
            score = 85
            score1 = 80
            attendance_days = 28
            
            select case(score)
                case(90:100)
                    grade = "优秀"
                    print *, "成绩等级: ", grade
                    print *, "恭喜，成绩非常出色！"
                    
                case(80:89)
                    grade = "良好"
                    print *, "成绩等级: ", grade
                    
                    if (attendance_days >= 25) then
                        print *, "出勤情况良好"

                        select case(score1)
                            case(85:89)
                                print*, "test case 1"
                            case(80:84)
                                print*, "test case 2"
                        end select
                    else
                        print *, "test ............"
                    end if
            
                case(60:79)
                    grade = "及格"
                    print *, "成绩等级: ", grade
                    
                case default
                    grade = "不及格"
                    print *, "成绩等级: ", grade
            end select

        end program grade_evaluator
