! gap_packed_char_array_ptr_write_variant — an association established inside a
! callee must ALIAS the caller's deferred-length CHARACTER array, not a copy.
!
! 判别轴 = 关联 vs 拷贝. A caller declares
!   character(:), allocatable, target :: chr(:)
! and a callee does ``p => x`` on its ``character(*), target :: x(:)`` dummy,
! then WRITES through ``p``. The caller then reads ``chr``:
!   * a true ASSOCIATION shows the new value in ``chr`` (and ``loc`` equal);
!   * a COPY-IN/COPY-OUT, or a pointer bound to a temporary, leaves ``chr``
!     holding what it had, so the write is LOST.
! The read-only assertions of gap_dg_pr113956 (loc/len/values) cannot tell the
! two apart — a copy reproduces every value — which is why this case writes.
!
! The last two assertions go the other way (write through ``chr``, read through
! ``p``), so a one-directional copy-back cannot satisfy the pair either.
module gap_packed_char_array_ptr_write_variant_m
  implicit none
contains
  subroutine bind_and_write(p, x)
    character(*), target  :: x(:)
    character(:), pointer :: p(:)
    p => x                        ! association, established in THIS frame
    if (size(p) /= 3) stop 1
    if (len(p)  /= 2) stop 2
    p(2) = "ZZ"                   ! write through the association
  end subroutine
end module

program gap_packed_char_array_ptr_write_variant
  use gap_packed_char_array_ptr_write_variant_m
  implicit none
  character(:), allocatable, target :: chr(:)
  character(:), pointer :: p(:)

  chr = ["ab", "cd", "ef"]
  call bind_and_write(p, chr)

  ! The association outlived the call...
  if (loc(chr) /= loc(p)) stop 3
  ! ...and what was written through it is in the caller's array.
  if (chr(2) /= "ZZ") stop 4
  if (any(chr /= ["ab", "ZZ", "ef"])) stop 5

  ! The other direction: writing the array is visible through the pointer.
  chr(1) = "YY"
  if (p(1) /= "YY") stop 6

  print *, "PASS"
end program
