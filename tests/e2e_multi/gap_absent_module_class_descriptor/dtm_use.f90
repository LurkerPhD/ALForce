! gap_absent_module_class_descriptor — the CONVERTED consumer.
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_15.F90
!         (json%initialize / json%get / file1%move — every one a type-bound
!          call on a type declared in a module outside the conversion set)
!
! Two type-bound calls with DIFFERENT ABI on the same shape:
!
!   call a%bump(4)   dtm_native is NOT converted — a native symbol, so its
!                    class(nt_t) passed-object dummy takes the compiler's
!                    {data, type_info} descriptor.
!   call b%bump(5)   dtm_conv IS converted — both sides generated, so its
!                    class(ct_t) passed-object dummy is the flat data pointer.
!
! Passing a descriptor for the second, or a data pointer for the first, is a
! wrong-value failure the diff prints as a wrong `conv_n` / `native_n`.

subroutine dtm_use(native_n, conv_n, ok)
    use dtm_native
    use dtm_conv
    implicit none

    integer, intent(out) :: native_n
    integer, intent(out) :: conv_n
    logical, intent(out) :: ok

    type(nt_t) :: a
    type(ct_t) :: b

    call a%bump(4)                  ! NATIVE binding → class descriptor
    call b%bump(5)                  ! CONVERTED binding → data pointer
    native_n = a%n
    conv_n = b%n
    ok = (native_n == 4) .and. (conv_n == 10)

end subroutine dtm_use
