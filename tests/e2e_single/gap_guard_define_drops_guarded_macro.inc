C An include-guard header defines a macro inside the guard.  Generated C++
C emits the guard's #define (the guard name appears in a conditional arm)
C but drops the sibling value #define, while the lowered body keeps the
C #ifndef arm that references the unexpanded value macro.
#ifndef GAP_GUARD_INC
#define GAP_GUARD_INC
#define GAP_NDIMS 5
#endif
