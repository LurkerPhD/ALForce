! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / readwrite_unf_direct_eor_1.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
! PR 30056 - exceeding the record length was misrepresented as an EOF
!            on read and ignored on write 
      program main
      integer i,j
      open (10, form="unformatted", access="direct", recl=4)
      write (10, rec=1, err=10) 1,2
      STOP 1
 10   continue
      read (10,  rec=1, err=20) i, j
      STOP 2
 20   continue
      close (10, status="delete")
      end
