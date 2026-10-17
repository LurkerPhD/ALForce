! A module's ENTRY point referenced from another procedure of the same module,
! and from a USING unit.
!
! An ENTRY is emitted as a function of the module that hosts it
! (``F2C_ABI_MODULE(m, n2)``), so a reference to the entry NAME must be
! mangled with that module.  The name was absent from the module's procedure
! sets, so ``module_proc_owner`` answered "" and the reference was emitted at
! the bare external symbol:
!   'n2_' was not declared in this scope
!
! Both reference sites are exercised — a sibling call inside the module
! (``n3``) and a call from a USING program — because they reach the owner
! lookup through different arms, and the entry is referenced as a FUNCTION
! (the subroutine form has its own, already-correct, lowering).
module m
  implicit none
contains
  function n1(a)
    integer :: n1, n2, a, b
    n1 = a * 2
    return
  entry n2(b)
    n2 = b + 7
    return
  end function n1
  function n3(d)
    integer :: n3, d
    n3 = n2(d) + n1(d)
    return
  end function n3
end module m

program module_entry_reference
  use m
  implicit none
  if (n1(3) /= 6) stop 1
  if (n2(3) /= 10) stop 2
  if (n3(3) /= 16) stop 3
  print *, n1(3), n2(3), n3(3)
end program module_entry_reference
