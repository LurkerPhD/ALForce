// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Fortran F90 POINTER array wrapper
//
// Supports two modes:
//   1. Owned (via ALLOCATE):  ptr_array owns heap memory
//   2. Aliased (via =>):      ptr_array points to existing target
//
//   Fortran:  real, pointer :: p(:)
//   allocate(p(5))    → p owns 5 elements
//   p => target       → p aliases target's data
//   p(i) = 1.0        → modifies whichever p points to
//   deallocate(p)     → frees owned memory, disassociates
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <cassert>
#include <algorithm>
#include <new>        // for std::nothrow
#include <initializer_list>

namespace f2c {

template<typename T, int N> struct arr;

template<typename T>
struct ptr_array {
    T* data_ = nullptr;
    std::size_t size_ = 0;

    ptr_array() = default;
    ptr_array(T* data, std::size_t sz) : data_(data), size_(sz) {}

    // Destructor does NOT auto-free — Fortran POINTER semantics require
    // explicit DEALLOCATE. Owned memory is managed via resize()/deallocate().

    T* data() { return data_; }
    const T* data() const { return data_; }
    std::size_t size() const { return size_; }

    T& operator[](std::size_t i) {
        assert(data_ != nullptr || size_ == 0);
        return data_[i];
    }
    const T& operator[](std::size_t i) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[i];
    }

    // Fortran 1-based () indexing
    T& operator()(int i) {
        assert(data_ != nullptr || size_ == 0);
        return data_[i - 1];
    }
    const T& operator()(int i) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[i - 1];
    }

    T* begin() { return data_; }
    T* end() { return data_ + size_; }
    const T* begin() const { return data_; }
    const T* end() const { return data_ + size_; }

    // Fortran array constructor assignment: p = {1.0, 2.0, 3.0}
    ptr_array& operator=(std::initializer_list<T> il) {
        delete[] data_;
        size_ = il.size();
        data_ = new (std::nothrow) T[size_]();
        if (data_) {
            std::copy(il.begin(), il.end(), data_);
        }
        return *this;
    }

    // Alias to [first, last) — non-owning view
    void assign(T* first, T* last) {
        data_ = first;
        size_ = last - first;
    }

    // Alias count elements (compatibility with codegen fallback)
    void assign(std::size_t count, const T& val) {
        data_ = nullptr;
        size_ = count;
    }

    // ALLOCATE: allocate heap memory (mimics Fortran ALLOCATE)
    void resize(std::size_t n) {
        data_ = new (std::nothrow) T[n]();
        size_ = data_ ? n : 0;
    }

    // Reset to disassociated state (no ownership to release — see deallocate)
    void clear() {
        data_ = nullptr;
        size_ = 0;
    }

    // Fortran DEALLOCATE
    void deallocate() {
        delete[] data_;
        data_ = nullptr;
        size_ = 0;
    }

    // Fortran F90 pointer assignment: p => target  →  p.bind_to(target)
    void bind_to(T& target) {
        data_ = &target;
        size_ = 1;
    }

    // Fortran array pointer to array: p => arr  →  p.bind_to(arr)
    template<int N>
    void bind_to(arr<T, N>& target) {
        data_ = target.data();
        size_ = static_cast<std::size_t>(target.capacity());
    }

    // Fortran array pointer to slice: p => arr(lo:hi)  →  p.bind_slice(arr, {lo, hi})
    // Accepts any type with .data() returning a pointer (f2c::arr<T>, std::vector, etc.)
    // Expects initializer_list with [lo, hi]
    template<typename U>
    void bind_slice(U& arr, std::initializer_list<int> range) {
        if (range.size() >= 2) {
            auto it = range.begin();
            int lo = *it++;
            int hi = *it;
            data_ = arr.data() + (lo - 1);  // Fortran is 1-based
            size_ = static_cast<std::size_t>(hi - lo + 1);
        }
    }

    // Alternative: bind to raw [first, last) — non-owning view (already exists as assign)
    void bind_to(T* first, T* last) { assign(first, last); }

    // Fortran NULLIFY: p => NULL()  →  p.nullify()
    void nullify() {
        data_ = nullptr;
        size_ = 0;
    }

    // Shrink-to-fit no-op (compatibility with codegen fallback)
    void shrink_to_fit() {}
};

} // namespace f2c
