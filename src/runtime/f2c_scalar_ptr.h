// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran scalar descriptor (POINTER / ALLOCATABLE)
//
//   Fortran:  real, pointer :: p          real, allocatable :: e
//   p => target       → p points to target's value
//   write(*,*) p      → prints the value that p points to
//   nullify(p)        → disassociates p
//   associated(p)     → checks if p is associated
//   allocate(e)       → e owns one element          → e.resize()
//   deallocate(e)     → releases it                 → e.deallocate()
//   allocated(e)      → checks it                   → allocated(e)
//   e = value         → assigns the target (allocating it when unallocated)
//
// One type serves both attributes because that is what the Fortran they
// come from has in common: a scalar descriptor holding (at most) one
// element, which the declaration's attribute decides how you may move.
// gfortran agrees structurally — both lower to a single pointer in the
// procedure ABI (``real, pointer :: p`` → ``real*& p``,
// ``type(t), allocatable :: e`` → ``struct t*& e``; verified with
// ``gfortran -fdump-tree-original``), so a descriptor passed by address
// is the object the native side defines.
//
// The key design choices:
//   * implicit conversion to T& keeps value contexts (write, arithmetic,
//     passing to a non-descriptor dummy) written the way Fortran wrote
//     them, without the caller naming the pointee;
//   * ``operator=(T*)`` is Fortran pointer assignment (``p => target``);
//   * ``operator=(const T&)`` is intrinsic assignment to the target, and
//     ALLOCATES an unallocated descriptor — F2018 10.2.1.3, the standard
//     rule that made ``allocated(e)`` true after a bare ``e = 5``;
//   * ``operator->`` reaches a derived type's component.  It cannot be
//     left to the implicit conversion: C++ looks a member up in the
//     object's own type FIRST, so ``e%stat`` spelled ``e.stat`` fails to
//     compile ("no member named 'stat'") rather than converting.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <type_traits>

namespace f2c {

// Recognises a scalar POINTER/ALLOCATABLE by SHAPE, so the logical-operator
// overloads below can take a descriptor operand EXACTLY (no conversion) and
// therefore outrank the built-in ``&&``/``||`` — see that block.
template<typename T> struct scalar_ptr;
template<typename T> struct is_scalar_ptr : std::false_type {};
template<typename T> struct is_scalar_ptr<scalar_ptr<T>> : std::true_type {};

template<typename T>
struct scalar_ptr {
    T* ptr_ = nullptr;

    scalar_ptr() = default;
    scalar_ptr(T* p) : ptr_(p) {}
    scalar_ptr(std::nullptr_t) : ptr_(nullptr) {}

    // Fortran pointer assignment: p => target  →  p = &target
    scalar_ptr& operator=(T* p) { ptr_ = p; return *this; }
    scalar_ptr& operator=(std::nullptr_t) { ptr_ = nullptr; return *this; }

    // Fortran pointer assignment whose target is ANOTHER descriptor:
    // ``p => q`` (both scalar POINTERs)  →  p.bind_ptr(q).  This SHARES the
    // target — the one thing ``p => q`` means (F2018 10.2.2) — and is
    // therefore a different statement from the intrinsic ``p = q`` below,
    // which copies the pointee.  Spelling it as a named method rather than
    // an ``operator=`` overload is deliberate: an overload taking a
    // ``scalar_ptr`` would be indistinguishable from the copy assignment,
    // so the two Fortran statements could not both be emitted.
    void bind_ptr(const scalar_ptr& other) { ptr_ = other.ptr_; }

    // Intrinsic assignment to the target: e = value.  An unallocated
    // descriptor is allocated by the assignment (F2018 10.2.1.3 — the
    // standard's rule for an allocatable variable, which is why
    // ``allocated(e)`` is true after a bare assignment).  A disassociated
    // POINTER assigned this way is illegal Fortran; the allocation is
    // defined behaviour rather than a null dereference, so the illegal
    // program fails visibly instead of corrupting memory.
    scalar_ptr& operator=(const T& v) {
        if (ptr_) *ptr_ = v; else ptr_ = new T(v);
        return *this;
    }

    // Descriptor-to-descriptor assignment: ``b = a`` between two scalar
    // ALLOCATABLE/POINTER objects copies the POINTEE (Fortran intrinsic
    // assignment), never the pointer — sharing storage is what ``b => a``
    // means, and that is a different statement.  This overload must be
    // declared explicitly: without it ``b = a`` is ambiguous-with-the-wrong-
    // winner, because the copy-assignment the compiler would generate hides
    // behind ``operator=(const T&)``, which the implicit ``operator T&()``
    // makes viable for a ``scalar_ptr`` argument — so ``b`` bound to
    // ``a``'s POINTEE by reference and the two descriptors tracked one
    // object (measured: ``b`` changed when ``a`` was reassigned, where
    // gfortran keeps them independent).  An unallocated destination is
    // allocated by the copy, exactly as in the value overload above.
    scalar_ptr& operator=(const scalar_ptr& rhs) {
        if (this == &rhs) return *this;
        if (!rhs.ptr_) { delete ptr_; ptr_ = nullptr; return *this; }
        if (ptr_) *ptr_ = *rhs.ptr_; else ptr_ = new T(*rhs.ptr_);
        return *this;
    }

    // Auto-dereference in value context: write(*,*) p  →  reads *p
    operator T&() { return *ptr_; }
    operator const T&() const { return *ptr_; }

    // Bool context: ``if (p)`` on a LOGICAL descriptor reads the POINTEE's
    // truth, the same way the two conversions above read it everywhere else.
    // It cannot be reached through them: when the pointee is itself a logical
    // wrapper (f2c_l4 / f2c_l8), getting from ``T&`` to ``bool`` would be a
    // SECOND user-defined conversion, which C++ forbids — so the descriptor
    // has to state the conversion (``common_ref`` in common.h and
    // ``data_var`` in f2c_data.h state the same one, for the same reason).
    // EXPLICIT, so it is found only by a contextual conversion to ``bool``
    // (if/while/! and the operators below) and never becomes a candidate in
    // ordinary implicit overload resolution.
    explicit operator bool() const { return static_cast<bool>(*ptr_); }

    // Component access: e%stat → e->stat.  The result is the pointee
    // itself, so a further ``%``/subscript/assignment on it behaves
    // exactly as it would on the target.
    T* operator->() { return ptr_; }
    const T* operator->() const { return ptr_; }

    // Explicit data() for runtime functions that need the raw pointer
    T* data() { return ptr_; }
    const T* data() const { return ptr_; }

    // ALLOCATE(e) — the descriptor owns one element.  Re-allocating an
    // already-allocated descriptor replaces the storage (Fortran would
    // raise a runtime error; keeping the descriptor consistent and
    // leak-free beats aborting a converted program — the same choice
    // fortran_char::resize documents).
    //
    // Returns the Fortran allocation STATUS — the ALLOCATE statement's STAT
    // variable receives this entry point's return value (see ``arr::resize``);
    // a void entry point does not compile once the statement assigns it.  The
    // status is the allocation's own outcome.
    //
    // The already-allocated ERROR CONDITION (F2018 7.5.6.3) is deliberately
    // NOT decided here: ``scalar_ptr<T>`` is the scalar descriptor of BOTH an
    // ALLOCATABLE and a POINTER (type_mapping), and only the ALLOCATABLE one
    // makes a re-ALLOCATE an error — measured: gfortran 13 / ifx 2021 report
    // STAT = 5014 / 151 for the allocatable form and 0 for the pointer form of
    // the same program, and this container cannot tell them apart.  Deciding
    // it needs the ALLOCATE statement to state WHICH one it is allocating; the
    // historical replace-in-place behaviour therefore stands.
    //
    // The new element is built BEFORE the old one is released: for a
    // derived type whose default constructor can throw, ``delete`` then
    // ``new`` would leave ``ptr_`` pointing at freed storage, and the next
    // ``deallocate()`` would free it a second time.
    int resize() {
        T* fresh = new T();
        delete ptr_;
        ptr_ = fresh;
        return 0;
    }

    // DEALLOCATE(e) — release the target and return to the unallocated
    // state, which is what makes ``allocated(e)`` false afterwards.
    void deallocate() { delete ptr_; ptr_ = nullptr; }

    // NULLIFY(p) — disassociate without releasing anything, so a pointer
    // that was bound to someone else's storage (``p => t``) never frees
    // it.
    void nullify() { ptr_ = nullptr; }

    // Comparison with nullptr (for NULLIFY checks)
    bool operator==(std::nullptr_t) const { return ptr_ == nullptr; }
    bool operator!=(std::nullptr_t) const { return ptr_ != nullptr; }
};

// ── Logical operators with a descriptor operand ────────────────
//
// ``p .AND. q`` / ``p .OR. q`` where either operand is a scalar
// POINTER/ALLOCATABLE.  They exist to keep such expressions unambiguous once
// ``operator bool`` (above) makes the BUILT-IN ``&&``/``||`` viable beside the
// logical type's own operators: C++ prefers neither, so an expression that
// compiled before the conversion stops compiling.
//
// The descriptor is recognised by SHAPE (``is_scalar_ptr``) and taken EXACTLY,
// by ``const scalar_ptr<T>&`` — no conversion.  That is what makes these win
// the resolution: the built-in needs a user conversion on that operand and
// these do not, so it is never the better candidate.  Being shape-keyed, not
// kind-keyed, is also why they cover a LOGICAL of ANY width and a descriptor
// whose element type cannot be told apart from an integer (``logical(1)`` and
// ``integer(1)`` are both ``scalar_ptr<int8_t>``) — a kind gate could not see
// those at all.
//
// The other operand is left open (any type) and the two truth values are
// combined directly, ``static_cast<bool>`` per operand, rather than by
// consulting the pointees' own operators: a second overload set inside the
// body would re-open the very ambiguity this resolves (a bare ``f2c_l4`` and a
// ``common_ref`` of the other width rank equally there).  The operand reaches
// ``bool`` by its own conversion — a logical, a raw ``bool``, or a wrapper
// (``common_ref``/``data_var``) that declares ``operator bool``.
//
// The result is ``bool``: a LOGICAL's kind only decides the width of the value
// stored, and every consumer here — a condition, an assignment to LOGICAL, a
// further ``.AND.`` — takes ``bool`` and re-canonicalizes it.
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && std::is_constructible_v<bool, const std::decay_t<U>&>,
                          int> = 0>
inline bool operator&&(const scalar_ptr<T>& a, const U& b) {
    return static_cast<bool>(a) && static_cast<bool>(b);
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && std::is_constructible_v<bool, const std::decay_t<U>&>,
                          int> = 0>
inline bool operator||(const scalar_ptr<T>& a, const U& b) {
    return static_cast<bool>(a) || static_cast<bool>(b);
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && std::is_constructible_v<bool, const std::decay_t<U>&>,
                          int> = 0>
inline bool operator&&(const U& a, const scalar_ptr<T>& b) {
    return static_cast<bool>(a) && static_cast<bool>(b);
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && std::is_constructible_v<bool, const std::decay_t<U>&>,
                          int> = 0>
inline bool operator||(const U& a, const scalar_ptr<T>& b) {
    return static_cast<bool>(a) || static_cast<bool>(b);
}

// Two descriptors — the pair the "other operand is a descriptor" exclusion
// above hands over, any element types (kind-mixed included).
template<typename T, typename U>
inline bool operator&&(const scalar_ptr<T>& a, const scalar_ptr<U>& b) {
    return static_cast<bool>(a) && static_cast<bool>(b);
}
template<typename T, typename U>
inline bool operator||(const scalar_ptr<T>& a, const scalar_ptr<U>& b) {
    return static_cast<bool>(a) || static_cast<bool>(b);
}

// ``scalar_ptr`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines for a scalar POINTER/ALLOCATABLE, so it must
// cross the ABI by ADDRESS.  ``data()`` is the descriptor's FIELD, which
// is why ``f2c_arg`` must not unwrap it (common.h's ``is_abi_descriptor``).
//
// Which of the two objects an actual argument hands over is the DUMMY's
// decision, not the actual's (F2018 15.5.2.4), and the adapters that spell
// each choice — ``f2c::descriptor_object`` for a descriptor dummy,
// ``f2c::target_object`` for any other — live in common.h beside
// ``f2c_arg``, in that module's ``is_abi_descriptor`` overload set.
template <typename T>
struct is_abi_descriptor<scalar_ptr<T>> : std::true_type {};

} // namespace f2c
