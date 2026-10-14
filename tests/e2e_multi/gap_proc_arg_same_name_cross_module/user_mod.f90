module user_mod
  implicit none
contains

  ! Generic sink: invokes the procedure handed to it.
  subroutine sink(f)
    interface
       subroutine f(n)
         integer, intent(in) :: n
       end subroutine f
    end interface
    call f(7)
  end subroutine sink

  ! Passes THIS module's own `callback` down as a procedure actual.
  subroutine run_user()
    call sink(callback)
  end subroutine run_user

  ! Name is unique inside user_mod, but not across the whole program.
  subroutine callback(n)
    integer, intent(in) :: n
    print '(A,I0)', 'user_mod callback ', n
  end subroutine callback

end module user_mod
