// ═══════════════════════════════════════════════════════════════
// alforce runtime — scalar storage allocation shared across the ABI
//
// A scalar object held behind a descriptor (``scalar_ptr<T>``,
// ``class_desc<T>``, ``poly``) can be allocated on one side of a mixed
// build and released on the other.  The native compiler's runtime owns its
// own block shape: ifort's ALLOCATE hands back an aligned payload with the
// raw allocation stored in the word below it (``for_allocate_handle``), so
// releasing that payload with plain ``delete`` aborts in glibc and must go
// through the same block shape instead.  Every f2c scalar allocation and
// release therefore goes through the helpers below, so both sides agree on
// the shape under either ABI.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <cstdlib>
#include <new>
#include <type_traits>
#include <utility>

namespace f2c {

namespace detail {

#ifdef F2C_ABI_IFORT
inline void* ifort_alloc_block(size_t bytes) {
    constexpr size_t align = 32;
    const size_t total = bytes + align + sizeof(void*);
    if (total < bytes) return nullptr;
    void* raw = std::malloc(total);
    if (!raw) return nullptr;
    const uintptr_t addr =
        (reinterpret_cast<uintptr_t>(raw) + sizeof(void*) + (align - 1)) & ~(align - 1);
    void* aligned = reinterpret_cast<void*>(addr);
    reinterpret_cast<void**>(aligned)[-1] = raw;
    return aligned;
}

inline void* ifort_calloc_block(size_t bytes) {
    constexpr size_t align = 32;
    const size_t total = bytes + align + sizeof(void*);
    if (total < bytes) return nullptr;
    void* raw = std::calloc(1, total);
    if (!raw) return nullptr;
    const uintptr_t addr =
        (reinterpret_cast<uintptr_t>(raw) + sizeof(void*) + (align - 1)) & ~(align - 1);
    void* aligned = reinterpret_cast<void*>(addr);
    reinterpret_cast<void**>(aligned)[-1] = raw;
    return aligned;
}

inline void ifort_free_block(void* ptr) {
    if (!ptr) return;
    std::free(reinterpret_cast<void**>(ptr)[-1]);
}
#endif

}  // namespace detail

// Construct one scalar of type E in storage of the ABI's block shape.
template<typename E, typename... Args>
inline E* scalar_new(Args&&... args) {
#ifdef F2C_ABI_IFORT
    void* mem = detail::ifort_alloc_block(sizeof(E));
    if (mem == nullptr) throw std::bad_alloc();
    try {
        return new (mem) E(std::forward<Args>(args)...);
    } catch (...) {
        detail::ifort_free_block(mem);
        throw;
    }
#else
    return new E(std::forward<Args>(args)...);
#endif
}

// Construct one scalar of type E holding a COPY of the Fortran value ``v``.
//
// Intrinsic assignment gives a derived-type value's ALLOCATABLE components
// their own storage (F2018 10.2.1.3 p2).  The type's generated copy
// ASSIGNMENT states that rule (``assign_component`` on a descriptor
// component), while its C++ copy constructor is the compiler-generated one
// and would memberwise-copy the descriptor fields, sharing the source's heap
// block.  A value copy therefore default-constructs — leaving every
// allocatable component unallocated — and assigns through the type's own
// rule.  Only a type that cannot take that path (not default-constructible
// or not assignable) falls back to its copy constructor.
template<typename E, typename V>
inline E* scalar_value_new(const V& v) {
    if constexpr (std::is_default_constructible_v<E>
                  && std::is_copy_assignable_v<E>) {
        E* d = scalar_new<E>();
        *d = v;
        return d;
    } else {
        return scalar_new<E>(v);
    }
}

// Destroy and release one scalar made by ``scalar_new`` (or by a native
// ALLOCATE of the same block shape).
template<typename E>
inline void scalar_delete(E* p) {
    if (p == nullptr) return;
#ifdef F2C_ABI_IFORT
    p->~E();
    detail::ifort_free_block(p);
#else
    delete p;
#endif
}

// Release the storage of a scalar clone whose value was transferred
// bitwise to a destination (``poly_array::assign_scalar_class``): the
// DESTINATION now owns the value's resources, so the clone's destructor
// must NOT run; only its allocation is handed back, through the same
// allocator ``scalar_new`` used.
inline void scalar_free_raw(void* p) {
    if (p == nullptr) return;
#ifdef F2C_ABI_IFORT
    detail::ifort_free_block(p);
#else
    ::operator delete(p);
#endif
}

}  // namespace f2c
