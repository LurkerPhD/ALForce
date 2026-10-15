! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / end_associate_label_1.f90
! Red: CONVERT_FAIL -- cluster lowering-failed
! Root cause (triage): HIR lowering failed (E030)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/50071
! A label in an END ASSOCIATE statement was ignored; as a result, a GOTO
! to such a label was rejected.
!
! Contributed by Tobias Burnus <burnus@net-b.de>

   integer :: i
   associate (j => i)
     goto 1
     print *, 'Hello'
1  end associate
end
