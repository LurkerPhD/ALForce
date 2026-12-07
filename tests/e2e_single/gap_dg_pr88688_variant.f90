! Discriminating variant test for gap_dg_pr88688 (F2018 19.5.1.6 construct association).
! Tests all axes that distinguish the authoritative poly_assoc fix from proxy fixes:
!   1a. Implicit associate name in SELECT TYPE (select type (gptr)) + TYPE IS (module var shadow + scope)
!   1b. Module polymorphic pointer in SELECT TYPE (select type (ap => gptr)) + CLASS DEFAULT
!   2. Finite polymorphic pointer selector (class(base_t), pointer) + CLASS DEFAULT
!   3. Polymorphic pointer array selector (class(*), pointer :: aptr(:)) + CLASS DEFAULT
!   4. Polymorphic pointer selector in ASSOCIATE (associate (ap => box%ptr))
module pr88688_var_mod
    implicit none

    type :: base_t
        integer :: v = 0
    end type base_t

    type, extends(base_t) :: ext_t
        integer :: extra = 0
    end type ext_t

    type :: box_t
        class(*), pointer :: ptr => null()
        class(base_t), pointer :: cptr => null()
        class(*), pointer :: aptr(:) => null()
    end type box_t

    class(*), pointer :: gptr => null()

contains

    subroutine set7_poly(p)
        class(*), pointer :: p
        select type (p)
            type is (integer)
                p = 7
        end select
    end subroutine set7_poly

    subroutine set9_arr(p)
        class(*), pointer :: p(:)
        select type (p)
            type is (integer)
                p(1) = 9
                p(2) = 10
        end select
    end subroutine set9_arr

    subroutine rebind_gptr(t)
        integer, pointer :: t
        gptr => t
    end subroutine rebind_gptr

    subroutine rebind_box_ptr(b, t)
        type(box_t), intent(inout) :: b
        integer, pointer :: t
        b%ptr => t
    end subroutine rebind_box_ptr

    subroutine rebind_box_cptr(b, t)
        type(box_t), intent(inout) :: b
        type(ext_t), pointer :: t
        b%cptr => t
    end subroutine rebind_box_cptr

    subroutine rebind_box_aptr(b, t)
        type(box_t), intent(inout) :: b
        integer, pointer :: t(:)
        b%aptr => t
    end subroutine rebind_box_aptr

end module pr88688_var_mod

program pr88688_variant
    use pr88688_var_mod
    implicit none

    integer, pointer :: i1, i2, k1, k2
    integer, pointer :: a1(:), a2(:)
    type(ext_t), pointer :: e1, e2
    type(box_t) :: box
    class(*), pointer :: lp
    class(*), pointer :: lpa(:)
    class(base_t), pointer :: lp_c
    integer :: seen_ext

    allocate(i1, i2, k1, k2)
    allocate(a1(2), a2(2))
    allocate(e1, e2)

    i1 = 1; i2 = 2
    k1 = 11; k2 = 22
    a1 = [100, 200]; a2 = [300, 400]
    e1%v = 10; e1%extra = 101
    e2%v = 20; e2%extra = 202

    ! Axis 1a: implicit associate name in SELECT TYPE + TYPE IS
    gptr => i1
    select type (gptr)
        type is (integer)
            call rebind_gptr(i2)
            gptr = 7
    end select
    if (i1 /= 7) stop 1
    if (i2 /= 2) stop 2

    ! Axis 1b: module polymorphic pointer in SELECT TYPE + CLASS DEFAULT
    i1 = 1
    gptr => i1
    select type (ap => gptr)
        class default
            call rebind_gptr(i2)
            lp => ap
            call set7_poly(lp)
    end select
    if (i1 /= 7) stop 10
    if (i2 /= 2) stop 11

    ! Axis 2: finite polymorphic class(base_t), pointer selector + CLASS DEFAULT
    box%cptr => e1
    seen_ext = 0
    select type (ap => box%cptr)
        class default
            call rebind_box_cptr(box, e2)
            ap%v = 55
            lp_c => ap
            select type (lp_c)
                type is (ext_t)
                    seen_ext = lp_c%extra
            end select
    end select
    if (e1%v /= 55) stop 3
    if (e2%v /= 20) stop 4
    if (seen_ext /= 101) stop 5

    ! Axis 3: polymorphic array selector + CLASS DEFAULT
    box%aptr => a1
    select type (ap => box%aptr)
        class default
            call rebind_box_aptr(box, a2)
            lpa => ap
            call set9_arr(lpa)
    end select
    if (a1(1) /= 9 .or. a1(2) /= 10) stop 6
    if (a2(1) /= 300 .or. a2(2) /= 400) stop 7

    ! Axis 4: ASSOCIATE with polymorphic pointer selector
    box%ptr => k1
    associate (ap => box%ptr)
        call rebind_box_ptr(box, k2)
        lp => ap
        call set7_poly(lp)
    end associate
    if (k1 /= 7) stop 8
    if (k2 /= 22) stop 9

    print *, "PASS", i1, i2, e1%v, e2%v, seen_ext, a1(1), a1(2), a2(1), a2(2), k1, k2
end program pr88688_variant
