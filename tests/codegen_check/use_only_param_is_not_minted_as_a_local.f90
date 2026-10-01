! CODEGEN_CHECK
! CHECK: HAS constexpr f2c_i
! CHECK: HAS nw = 3;
! CHECK: NOT nw = {0};
!
!     Both assertions are written WITHOUT the integer width on purpose.
!     The default INTEGER is 4 bytes or 8 depending on the build, so
!     ``constexpr f2c_i4 nw = 3;`` would fail in the 8-byte build -- a
!     failure about the suite, not about the thing being asserted.  The
!     substring ``nw = 3;`` and the substring ``nw = {0};`` are each
!     present in both widths, so one pair covers all four configurations
!     with no hole.  (``CHECK[I4]``/``CHECK[I8]`` is the other way out,
!     but it is for shapes that genuinely differ between the builds; here
!     only the prefix differs, so it is not needed.)
!
!     A name imported by ``USE kg, ONLY : NW`` where ``NW`` is a PARAMETER
!     must not be minted again as an implicit LOCAL in the using unit.
!
!     The import set carried bare names, so a PARAMETER arriving that way
!     was not in the using unit's declared set; the implicit resolver then
!     gave it a local of its own:
!
!         void F2C_ABI_MODULE(kh, touch)() {
!             f2c_i4 nw = {0};      <-- shadows the module's PARAMETER
!             f2c::write(6), nw;
!         }
!
!     while the defining module emits the real one (``constexpr f2c_i4 nw
!     = 3;``).  One program, two ``nw``, and the inner one wins wherever it
!     is live -- the same "one consumer reads it, the other silently does
!     not" shape as the rest of that audit series.
!
!     Severity, stated honestly rather than inflated: the shape was NOT
!     shown to produce a wrong answer.  For a while the reference was
!     constant-folded to the literal, which leaves the shadow dead code;
!     today the emitted reference is the name itself (``f2c::write(6), nw;``
!     -- see the generated text), so the shadow is live but resolves to the
!     same value.  Neither corpus contains the shape.  It is pinned anyway
!     because a redundant, wrongly-typed local shadowing a constant is a
!     trap the moment folding does not apply, and because it is
!     unambiguously wrong at the declaration, which is where this asserts.
!
!     Two assertions, and they are a pair: the positive one proves the unit
!     was converted and the defining module emitted the PARAMETER (so the
!     negative one is not passing over a fixture that never got that far),
!     and the negative one is the guard.  A ``NOT`` alone could sit green
!     on a unit that was never emitted at all.
      MODULE CGKG
      INTEGER, PARAMETER :: NW = 3
      END MODULE CGKG

      MODULE CGKH
      USE CGKG, ONLY : NW
      IMPLICIT NONE
      CONTAINS
      SUBROUTINE TOUCH
      WRITE(*,*) NW
      END SUBROUTINE TOUCH
      END MODULE CGKH

      PROGRAM CGP
      USE CGKH
      CALL TOUCH
      END
