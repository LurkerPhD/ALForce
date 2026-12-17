// ABI layout probe (gfortran): a runtime descriptor that is a member of a
// converted derived type must occupy exactly the bytes the native compiler's
// record layout gives the same Fortran declaration.
//
// Paired with abi_layout_ifort.cpp.  The descriptor layout is chosen at
// COMPILE time by F2C_ABI_* (see fortran_descriptor_gfortran.cpp), so the two
// layouts cannot coexist in one TU; each probe pins its own ABI regardless of
// the configuration it is built under.
//
// Expected values are MEASURED with gfortran (storage_size of a type holding
// one component of each kind):
//   real(8), allocatable :: a               -> 8
//   class(base_t), allocatable :: a         -> 16
//   class(*), allocatable :: a              -> 24
//   real(8), allocatable :: a(:)            -> 64
//   real(8), allocatable :: a(:,:)          -> 88
//   character(len=:), allocatable :: s      -> 16
// Every descriptor is followed by a real(8) ``tail``: its offset is where the
// NEXT component of the record lands.  A private C++ field in a descriptor
// (an ``owned_`` / ``owns`` flag) shifts ``tail``, and native Fortran code
// that reads or writes the record by its own layout then lands inside the
// C++ descriptor.
//
// Offsets are taken by pointer difference, not offsetof: these descriptors
// are not standard-layout types and offsetof would trip -Winvalid-offsetof
// (the suite builds with -Werror).
#undef F2C_COMPILER_IFORT
#undef F2C_ABI_IFORT
#ifndef F2C_COMPILER_GFORTRAN
#define F2C_COMPILER_GFORTRAN
#endif
#ifndef F2C_ABI_GFORTRAN
#define F2C_ABI_GFORTRAN
#endif
#include "runtime/common.h"
#include "runtime/f2c_scalar_ptr.h"
#include "runtime/f2c_class_desc.h"
#include "runtime/fortran_descriptor.h"
#include "runtime/fortran_string.h"

#include "check.h"

namespace {

struct Base { int x; };

struct WithScalarAlloc { f2c::scalar_ptr<f2c_r8> d; f2c_r8 tail; };
struct WithClassAlloc  { f2c::class_desc<Base> d; f2c_r8 tail; };
struct WithPolyAlloc   { f2c::poly d; f2c_r8 tail; };
struct WithArr1Alloc   { f2c::fortran_array<f2c_r8, 1> d; f2c_r8 tail; };
struct WithArr2Alloc   { f2c::fortran_array<f2c_r8, 2> d; f2c_r8 tail; };
struct WithCharAlloc   {
    f2c::char_component_storage d;
#ifdef F2C_ABI_IFORT
    static constexpr size_t _d_length = 0;
#else
    size_t _d_length = 0;
#endif
    f2c_r8 tail;
};

template <typename S>
long tail_offset(const S& s) {
    return static_cast<long>(reinterpret_cast<const char*>(&s.tail)
                             - reinterpret_cast<const char*>(&s));
}

}  // namespace

// Runtime checks, not static_assert: a probe that does not compile is a
// build failure rather than a verdict, and the zero-warning gate would
// refuse to commit the red case.
int main() {
    CHECK_EQ((long)sizeof(f2c::scalar_ptr<f2c_r8>), 8L);
    CHECK_EQ((long)sizeof(f2c::class_desc<Base>), 16L);
    CHECK_EQ((long)sizeof(f2c::poly), 24L);
    CHECK_EQ((long)sizeof(f2c::fortran_array<f2c_r8, 1>), 64L);
    CHECK_EQ((long)sizeof(f2c::fortran_array<f2c_r8, 2>), 88L);
    { WithScalarAlloc s{}; CHECK_EQ(tail_offset(s), 8L); }
    { WithClassAlloc  s{}; CHECK_EQ(tail_offset(s), 16L); }
    { WithPolyAlloc   s{}; CHECK_EQ(tail_offset(s), 24L); }
    { WithArr1Alloc   s{}; CHECK_EQ(tail_offset(s), 64L); }
    { WithArr2Alloc   s{}; CHECK_EQ(tail_offset(s), 88L); }
    { WithCharAlloc   s{}; (void)s._d_length; CHECK_EQ(tail_offset(s), 16L); }
    return rt_check::done();
}
