! CODEGEN_CHECK
! CHECK: F2C_COMMON(blk), a
! CHECK: NOT F2C_COMMON(blk), pad
!
! common_in_a_dead_branch_does_not_lay_out_the_block — a COMMON statement in a
! conditional branch this file's build does NOT compile must not define the
! block: its members and their byte offsets come from the declaration the
! build compiles.
!
! Source shape (016/013 family): the `#ifdef` branch declares one more member
! than the build's `#else`, so a layout that merges both puts `a` at offset 4
! of an 8-byte block, while the native build has `a` at offset 0 of a 4-byte
! block.  This is the memory-layout invariant (a COMMON's member offsets must
! map byte-identically to the native layout), and it is why the assertion is
! on the BINDING LIST rather than on stdout: a wrong layout is self-consistent
! inside one translation unit — every reference and every binding uses the
! same (wrong) offset — so a run prints the right number either way.  Only the
! emitted binding shows which members the block actually has.
!
! F2C_COMMON chains the members' byte offsets in the order written, so the
! binding list IS the layout: `F2C_COMMON(blk), a` is a 4-byte block with `a`
! at 0, and `F2C_COMMON(blk), pad, a` is an 8-byte block with `a` at 4.
PROGRAM CMDEAD
  IMPLICIT NONE
  REAL PAD, A
#ifdef F2C_TEST_UNUSED_MACRO
  COMMON /BLK/ PAD, A
#else
  COMMON /BLK/ A
#endif
  A = 5.0
  WRITE (6, '(A,F6.1)') 'A=', A
END PROGRAM CMDEAD
