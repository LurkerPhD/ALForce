module other_mod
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

  ! Symmetric with user_mod: passes THIS module's own `callback`.
  ! Whichever of the two same-named procedures wins the global
  ! name->module map, the other module's TU must reference a symbol it
  ! does not declare.
  subroutine run_other()
    call sink(callback)
  end subroutine run_other

  subroutine callback(n)
    integer, intent(in) :: n
    print '(A,I0)', 'other_mod callback ', n
  end subroutine callback

end module other_mod
