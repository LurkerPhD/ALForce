// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran F90 POINTER scalar wrapper
//
//   Fortran:  real, pointer :: p
//   p => target       → p points to target's value
//   write(*,*) p      → prints the value that p points to
//   nullify(p)        → disassociates p
//   associated(p)     → checks if p is associated
//
// The key design choice: implicit conversion to T& allows
// transparent use in value contexts (write, assignment RHS),
// while operator=(T*) handles Fortran pointer assignment.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>

namespace f2c {

template<typename T>
struct scalar_ptr {
    T* ptr_ = nullptr;

    scalar_ptr() = default;
    scalar_ptr(T* p) : ptr_(p) {}
    scalar_ptr(std::nullptr_t) : ptr_(nullptr) {}

    // Fortran pointer assignment: p => target  →  p = &target
    scalar_ptr& operator=(T* p) { ptr_ = p; return *this; }
    scalar_ptr& operator=(std::nullptr_t) { ptr_ = nullptr; return *this; }

    // Auto-dereference in value context: write(*,*) p  →  reads *p
    operator T&() { return *ptr_; }
    operator const T&() const { return *ptr_; }

    // Explicit data() for runtime functions that need the raw pointer
    T* data() { return ptr_; }
    const T* data() const { return ptr_; }

    // Comparison with nullptr (for NULLIFY checks)
    bool operator==(std::nullptr_t) const { return ptr_ == nullptr; }
    bool operator!=(std::nullptr_t) const { return ptr_ != nullptr; }
};

} // namespace f2c
