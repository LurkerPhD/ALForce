! A bare READ (no input list) on an UNFORMATTED sequential connection
! advances by exactly ONE record.
!
! F2018 12.6.4.2: a data transfer statement with no input/output list still
! performs a record advance.  On a sequential unformatted connection that
! means the next record is skipped — its header marker, its data and its
! trailer marker — and the statement leaves the connection at the start of
! the record after it.  It is the only way to walk an unformatted file whose
! records carry no data the program wants.
!
! The lowering emits such a statement as `_consume_record()`, and that
! routine ran the FORMATTED sequential reader: it read to the next newline,
! which in a binary file is the next 0x0A byte anywhere in it — or, with none
! before the buffer filled, the whole file.  Measured on MYSTRAN's
! UTIL/READ_L5A_UG_FOR_SUBCASE.f90, which seeks to a later subcase's
! displacement vector by skipping `(ISUB-1)*NDOFG` records this way:
!
!   *ERROR   904: EOF/EOR WITH IOSTAT = -1 ENCOUNTERED READING FROM THE
!   FOLLOWING FILE ON RECORD NUMBER 1
!
! — the first skip consumed the entire file, so every later READ hit EOF.
!
! The case writes four records, then reloads them at three successive
! starting records, skipping with a bare READ.  It asserts the VALUE each
! reload produced, so an implementation that skips the wrong NUMBER of
! records fails even when it no longer hits EOF.
program unf_skip
  implicit none
  integer :: i, k, ios
  real(8) :: got(3, 4)

  open(10, file='unf_skip.dat', status='replace', form='unformatted', &
       action='write')
  do k = 1, 4
     do i = 1, 4
        write(10) real(k*100 + i, 8)
     end do
  end do
  close(10)

  ! Reload starting at record 2, 3 and 4 respectively; each reload skips
  ! (k-1)*4 records with a bare READ before reading four values.
  do k = 2, 4
     open(10, file='unf_skip.dat', status='old', form='unformatted', &
          action='read')
     rewind(10)
     do i = 1, (k-1)*4
        read(10, iostat=ios)
        if (ios /= 0) then
           print '(A,I0,A,I0,A,I0)', 'SKIP FAILED at subcase ', k, &
                ' record ', i, ' iostat ', ios
        end if
     end do
     do i = 1, 4
        read(10, iostat=ios) got(k-1, i)
        if (ios /= 0) then
           print '(A,I0,A,I0,A,I0)', 'READ FAILED at subcase ', k, &
                ' record ', i, ' iostat ', ios
        end if
     end do
     close(10)
  end do

  do k = 1, 3
     print '(I2,4F8.1)', k, got(k,1), got(k,2), got(k,3), got(k,4)
  end do
end program
