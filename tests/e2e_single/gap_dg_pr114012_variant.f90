! ------------------------------------------------------------------------
! Discriminating variant for gap_dg_pr114012:
! Verifies that passing a finite polymorphic entity (class(base_int))
! whose dynamic type is an extension (ext_int) into class(*) preserves
! the runtime dynamic type and extension payload, and that parenthesized
! polymorphic actuals (x) deep-copy without aliasing x.
! ------------------------------------------------------------------------

program gap_dg_pr114012_variant
  implicit none

  type :: base_int
     integer :: val = 2
  end type base_int

  type, extends(base_int) :: ext_int
     integer :: extra = 0
  end type ext_int

  interface assignment(=)
     procedure assign
  end interface
  interface operator(-)
     procedure neg_ext
  end interface

  type(ext_int) :: i
  class(base_int), allocatable :: p
  integer :: count_assign, count_neg

  count_assign = 0
  count_neg = 0

  i = 1
  if (count_assign /= 1 .or. count_neg /= 0) stop 1
  if (i%val /= 1 .or. i%extra /= 10) stop 2

  i = -i
  if (count_assign /= 2 .or. count_neg /= 1) stop 3
  if (i%val /= -1 .or. i%extra /= 10) stop 4

  i = neg_ext(i)
  if (count_assign /= 3 .or. count_neg /= 2) stop 5
  if (i%val /= 1 .or. i%extra /= -10) stop 6

  i = (neg_ext(i))
  if (count_assign /= 4 .or. count_neg /= 3) stop 7
  if (i%val /= -1 .or. i%extra /= 10) stop 8

  i = -neg_ext(i)
  if (count_assign /= 5 .or. count_neg /= 5) stop 9
  if (i%val /= -1 .or. i%extra /= -10) stop 10

  ! Forwarding a class(base_int) dummy holding ext_int to class(*), intent(in)
  allocate(ext_int :: p)
  select type (p)
  type is (ext_int)
     p%val = 7
     p%extra = 77
  class default
     stop 11
  end select
  call forward_class_to_poly(p)

  ! Parenthesized (p) passed to class(base_int), intent(inout) must not alias p
  call mutate_poly((p))
  select type (p)
  type is (ext_int)
     if (p%val /= 7 .or. p%extra /= 77) stop 12
  class default
     stop 13
  end select

  print *, i%val, i%extra, count_assign, count_neg

contains

  subroutine assign(field, val)
    type(ext_int), intent(out) :: field
    class(*), intent(in) :: val

    count_assign = count_assign + 1

    select type (val)
    type is (integer)
       field%val = val
       field%extra = val * 10
    type is (ext_int)
       field%val = val%val
       field%extra = val%extra
    type is (base_int)
       ! Proxy fixes that slice ext_int to base_int or use static tag land here
       stop 99
    class default
       stop 98
    end select
  end subroutine assign

  function neg_ext(input_field) result(output_field)
    class(base_int), intent(in) :: input_field
    class(base_int), allocatable :: output_field

    allocate(ext_int :: output_field)
    count_neg = count_neg + 1

    select type (output_field)
    type is (ext_int)
       select type (input_field)
       type is (ext_int)
          output_field%val = -input_field%val
          output_field%extra = input_field%val * 10
       class default
          stop 96
       end select
    class default
       stop 97
    end select
  end function neg_ext

  subroutine check_poly_ext(x)
    class(*), intent(in) :: x
    select type (x)
    type is (ext_int)
       if (x%val /= 7 .or. x%extra /= 77) stop 20
    type is (base_int)
       stop 21
    class default
       stop 22
    end select
  end subroutine check_poly_ext

  subroutine forward_class_to_poly(x)
    class(base_int), intent(in) :: x
    call check_poly_ext(x)
  end subroutine forward_class_to_poly

  subroutine mutate_poly(x)
    class(base_int) :: x
    select type (x)
    type is (ext_int)
       x%val = 999
       x%extra = 888
    class default
       stop 23
    end select
  end subroutine mutate_poly

end program gap_dg_pr114012_variant
