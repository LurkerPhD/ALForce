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
#include <initializer_list>
#include <type_traits>
#include <utility>
#include "f2c_null.h"
#include "f2c_scalar_alloc.h"

namespace f2c {

// The NULL() sentinel (defined in common.h, after this header).  Declared so
// the descriptor can take it DIRECTLY: copy-initializing a class type from a
// different class type admits only its own constructors (or the source's
// conversion functions yielding it), never a constructor reached through a
// further user-defined conversion — so a pointer INITIALIZED to NULL()
// (``integer, pointer :: p => NULL()``, F2018 5.2.3) needs this constructor
// to exist, not merely a convertible sentinel.
struct null_ptr_t;

// Recognises a scalar POINTER/ALLOCATABLE by SHAPE, so the logical-operator
// overloads below can take a descriptor operand EXACTLY (no conversion) and
// therefore outrank the built-in ``&&``/``||`` — see that block.
template<typename T> struct scalar_ptr;
template<typename T> struct is_scalar_ptr : std::false_type {};
template<typename T> struct is_scalar_ptr<scalar_ptr<T>> : std::true_type {};

template<typename T>
struct scalar_ptr {
    // The ONLY data member.  ``sizeof(scalar_ptr<T>) == sizeof(T*)`` is an ABI
    // invariant, not a tidy-up: a scalar ALLOCATABLE / POINTER component of a
    // derived type is ONE data pointer in the native compilers' record layout
    // (gfortran and ifort both: 8 bytes), and every component after it sits
    // at the offset that layout gives.  A second private word here shifts
    // them, so native Fortran code reading or writing the record lands inside
    // this descriptor (measured: gap_scalar_alloc_component_layout, where a
    // native write of ``trailing`` reached offset 8 while the converted read
    // saw offset 16).  tests/runtime/abi_layout_*.cpp pins the size.
    //
    // There is consequently no "owns the pointee" bit.  Who may release the
    // storage is decided by the STATEMENT, which the Fortran standard
    // restricts: DEALLOCATE and the allocation-releasing paths of an
    // intrinsic assignment act on ALLOCATED storage only (a pointer must be
    // associated with a target allocated by ALLOCATE for DEALLOCATE to be
    // conforming, F2018 9.7.3.2), and a pointer ASSOCIATION goes through
    // ``bind_ptr`` / ``operator=(T*)``, which never release anything.
    T* ptr_ = nullptr;

    scalar_ptr() = default;
    scalar_ptr(T* p) : ptr_(p) {}
    scalar_ptr(std::nullptr_t) : ptr_(nullptr) {}
    // ``p => NULL()`` (F2018 16.9.141): the sentinel names a DISASSOCIATED
    // pointer, and for an owning descriptor that is simply a cleared
    // pointer.  Taken directly (rather than through its null-pointer
    // conversion) because a copy-initialization allows only ONE user-defined
    // conversion, and the sentinel's conversion plus this constructor would
    // be two.
    scalar_ptr(null_ptr_t) : ptr_(nullptr) {}

    // A structure constructor's ALLOCATABLE component: ``t{value}`` stores
    // the value IN the component, so the descriptor ALLOCATES it (F2018
    // 7.5.6 / 10.2.1.3 — the same rule ``operator=(const T&)`` below
    // states for an intrinsic assignment, and the same one a bare
    // assignment to an unallocated allocatable has).  Without it the braced
    // initializer had no way to reach the component's storage and the
    // whole constructor failed to compile (measured:
    // gap_dg_finalize_38's ``notfinalizable{simple{42}}``).
    scalar_ptr(const T& v) : ptr_(scalar_value_new<T>(v)) {}

    // Fortran pointer assignment: p => target  →  p = &target
    scalar_ptr& operator=(T* p) { ptr_ = p; return *this; }
    // The same statement when the target's DECLARED type extends the
    // pointer's (F2018 10.2.2): the pointer designates the target's PARENT
    // part, reached through the struct's EXTENDS conversion operator.  The
    // exact overload above still serves the same element type; this one is
    // instantiated only for a differing one, and a target that cannot
    // convert to ``T&`` fails to compile at the call — which is the right
    // answer for an association Fortran does not allow.
    // The EXTENDS case only.  The constraint is the Fortran rule itself
    // (F2018 10.2.2: the target's declared type is the pointer's type or an
    // extension of it), so ``U*`` must actually convert to ``T*``.  Without
    // it this template is an EXACT match for every unrelated pointer —
    // ``p = "abc"`` on a ``scalar_ptr<fstring<3>>`` bound ``const char*``
    // here and then failed inside the body, instead of letting the CHARACTER
    // value convert to ``T`` and reach the intrinsic-assignment overload
    // (measured: gap_dg_allocatable_scalar_8/12, gap_dg_move_alloc_19,
    // gap_dg_value_optional_1).
    template<typename U,
             std::enable_if_t<std::is_convertible_v<U*, T*>, int> = 0>
    scalar_ptr& operator=(U* p) {
        ptr_ = p ? &static_cast<T&>(*p) : nullptr;
        return *this;
    }
    // The same association where the target is reached through a
    // const-qualified expression: ``ptr => model%par_real(i)`` with ``model``
    // a ``class(t), intent(in)`` dummy, which crosses the ABI as a const
    // reference, so the component's address is a ``const T*``.  A POINTER has
    // no const qualification in Fortran — the qualifier belongs to the
    // designator it was read through, not to the pointer — so the
    // association is well formed and the constness ends here (measured:
    // gap_dg_pr99602b).
    scalar_ptr& operator=(const T* p) {
        ptr_ = const_cast<T*>(p); return *this;
    }
    scalar_ptr& operator=(std::nullptr_t) {
        ptr_ = nullptr; return *this;
    }
    scalar_ptr& operator=(null_ptr_t) {
        ptr_ = nullptr; return *this;
    }

    // Fortran pointer assignment whose target is ANOTHER descriptor:
    // ``p => q`` (both scalar POINTERs)  →  p.bind_ptr(q).  This SHARES the
    // target — the one thing ``p => q`` means (F2018 10.2.2) — and is
    // therefore a different statement from the intrinsic ``p = q`` below,
    // which copies the pointee.  Spelling it as a named method rather than
    // an ``operator=`` overload is deliberate: an overload taking a
    // ``scalar_ptr`` would be indistinguishable from the copy assignment,
    // so the two Fortran statements could not both be emitted.
    void bind_ptr(const scalar_ptr& other) {
        ptr_ = other.ptr_;
    }

    // The same association where the TARGET's declared type EXTENDS the
    // pointer's (F2018 10.2.2: the declared type of the pointer shall be an
    // ancestor of the target's, and the pointer then designates the target's
    // PARENT part).  The emitted structs state EXTENDS as CONTAINMENT plus a
    // conversion operator (``operator ::parent&()``), so the parent object is
    // reached through that conversion — the association SHARES the child's
    // storage, never a copy.  A member template (not an overload with a
    // signature-level ``is_base_of``/``is_convertible``): the traits need the
    // ELEMENT complete, and this class is instantiated while a recursive
    // element type is still incomplete (see the note on the value overload
    // below).  It is instantiated only at a call that asks for it, and the
    // same element type keeps the exact overload above.
    template<typename U>
    void bind_ptr(const scalar_ptr<U>& other) {
        ptr_ = other.ptr_ ? &static_cast<T&>(*other.ptr_) : nullptr;
    }

    // Fixed-length CHARACTER scalar pointers keep their declared length
    // and replace only the target data address (mirroring fstring_view::bind_address).
    template<typename U>
    void bind_address(const scalar_ptr<U>& other) {
        ptr_ = other.ptr_ ? reinterpret_cast<T*>(const_cast<char*>(other.ptr_->data())) : nullptr;
    }
    template<typename A, std::enable_if_t<!is_scalar_ptr<std::decay_t<A>>::value, int> = 0>
    void bind_address(const A& t) {
        ptr_ = t.data() ? reinterpret_cast<T*>(const_cast<char*>(t.data())) : nullptr;
    }

    // Intrinsic assignment to the target: e = value.  An unallocated
    // descriptor is allocated by the assignment (F2018 10.2.1.3 — the
    // standard's rule for an allocatable variable, which is why
    // ``allocated(e)`` is true after a bare assignment).  A disassociated
    // POINTER assigned this way is illegal Fortran; the allocation is
    // defined behaviour rather than a null dereference, so the illegal
    // program fails visibly instead of corrupting memory.
    scalar_ptr& operator=(const T& v) {
        if (ptr_) *ptr_ = v;
        else ptr_ = scalar_value_new<T>(v);
        return *this;
    }

    // The same intrinsic assignment where the VALUE is not a ``T`` but
    // something the element type itself accepts — ``e = 'abc'`` on a
    // deferred-length CHARACTER descriptor, whose element is the string type
    // that knows how to take a character literal.  The Fortran statement is
    // one assignment to the target, so it is forwarded to the target's own
    // assignment.  The exclusions keep every other overload's resolution
    // untouched (a value that is already a ``T``, a pointer to one, the null
    // sentinel, another descriptor).
    //
    // Every "does this fit" test is deliberately in the BODY, not in the
    // signature: this class is instantiated while its element type is still
    // INCOMPLETE (a recursive ``type(node)`` whose component is
    // ``type(node), pointer``), and a signature-level trait that needs the
    // complete type — ``is_assignable``, ``is_convertible<..., T*>`` — is
    // evaluated then and fails to compile (measured:
    // gap_recursive_contains_lambda).  A ``T*`` value reaches the specific
    // pointer-assignment overload below, which needs no exclusion here.
    template<typename U, std::enable_if_t<
        !std::is_same_v<std::decay_t<U>, T> &&
        !std::is_same_v<std::decay_t<U>, scalar_ptr> &&
        !std::is_same_v<std::decay_t<U>, std::nullptr_t> &&
        !std::is_same_v<std::decay_t<U>, null_ptr_t> &&
        // Every POINTER is a Fortran pointer assignment, never a value: the
        // specific ``operator=(T*)`` above handles the element's own type,
        // and one to a DIFFERENT element type has no association this
        // representation can make (it would be a silent object/copy
        // confusion).  A character LITERAL is an array, not a pointer, and
        // is a value like any other.  Both traits are answerable for an
        // incomplete ``T``, so they are safe in the signature.
        !(std::is_pointer_v<std::decay_t<U>> &&
          !std::is_array_v<std::remove_reference_t<U>>), int> = 0>
    scalar_ptr& operator=(U&& v) {
        static_assert(std::is_assignable_v<T&, U>,
                      "the element type of this descriptor cannot be "
                      "assigned this value");
        if (ptr_) *ptr_ = std::forward<U>(v);
        else {
            // Default-construct then ASSIGN: the value may be accepted by
            // the element type's assignment but not by any constructor it
            // has (``fstring_dyn`` has an explicit SIZE constructor, so
            // forwarding a character literal to ``new T(...)`` selected it).
            ptr_ = scalar_new<T>();
            *ptr_ = std::forward<U>(v);
        }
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
        if (!rhs.ptr_) {
            // Intrinsic assignment of an unallocated source deallocates the
            // destination (F2018 10.2.1.3).  An association is never the
            // destination of this statement: a POINTER component is copied
            // by ``bind_ptr`` in the owning type's generated assignment.
            scalar_delete(ptr_);
            ptr_ = nullptr;
            return *this;
        }
        if (ptr_) *ptr_ = *rhs.ptr_;
        else ptr_ = scalar_value_new<T>(*rhs.ptr_);
        return *this;
    }

    // MOVE_ALLOC(FROM, TO) — TO takes FROM's ALLOCATION and FROM becomes
    // unallocated (F2018 16.9.137).  This is not an assignment: nothing is
    // copied, the storage changes hands, so it cannot be expressed by
    // ``operator=`` (which is intrinsic assignment — it copies the pointee
    // and leaves FROM allocated).
    //
    // The element types may DIFFER: ``class(bar), allocatable :: to`` may
    // take ``type(bar2), allocatable :: from``, and the allocation's dynamic
    // type is the source's.  Storing the address as ``T*`` keeps the whole
    // object (no slicing), which is what a polymorphic allocatable holds.
    template<typename U>
    void take_alloc_from(scalar_ptr<U>& from) {
        static_assert(std::is_convertible_v<U&, T&>,
                      "MOVE_ALLOC needs the source's type to be an extension "
                      "of the destination's");
        scalar_delete(ptr_);
        if constexpr (std::is_convertible_v<U*, T*>) {
            ptr_ = from.ptr_;
        } else {
            // An EXTENDS relationship crosses as the parent stored in the
            // extension (its first subobject), so the base address is the
            // extension's own — obtained through the conversion the
            // generated type states, not by reinterpreting the pointer.
            ptr_ = from.ptr_ ? &static_cast<T&>(*from.ptr_) : nullptr;
        }
        from.ptr_ = nullptr;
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

    // Substring of the target: ``e(lo:hi)`` on a deferred-length CHARACTER
    // descriptor is the POINTEE's substring (F2018 R1029 — the designator's
    // substring is part of the target).  Forwarded rather than reimplemented
    // so the character class keeps the only copy of the bound rule
    // (measured: ``err_msg2(1:8)`` on an OPTIONAL deferred-length POINTER
    // dummy, gfortran.dg/optional_deferred_char_1.f90).  The parameter is an
    // explicit ``initializer_list<int>`` because a braced-init-list is a
    // non-deduced context for a template.
    auto operator()(std::initializer_list<int> il) { return (*ptr_)(il); }
    auto operator()(std::initializer_list<int> il) const {
        return (*ptr_)(il);
    }

    // Explicit data() for runtime functions that need the raw pointer
    T* data() { return ptr_; }
    const T* data() const { return ptr_; }

    // LEN() of the POINTEE — what a CHARACTER pointer's hidden length slot
    // carries at a call site (``call foo(p)`` passes ``p.len()`` for
    // ``character(5), pointer :: p``, F2018 15.5.2.2).  The width is a
    // property of the OBJECT's declaration, not of the allocation, so a
    // disassociated descriptor still answers it — which is why the
    // unallocated case reads a default-constructed value rather than
    // dereferencing null.  The member is a template so it exists only for a
    // pointee that HAS a length (never for a numeric scalar).
    template<typename U = T,
             typename = decltype(std::declval<const U&>().len())>
    std::size_t len() const {
        if (ptr_) return ptr_->len();
        const U _unallocated{};
        return _unallocated.len();
    }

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
    // The already-allocated ERROR CONDITION (F2018 7.5.6.3): with a STAT=
    // reporter in scope (``alloc_stat_has_stat``, statement state the
    // lowering sets — see ``arr::resize``) the re-ALLOCATE of a descriptor
    // that already holds storage reports the reference compiler's POSITIVE
    // status and leaves the object exactly as it was.  Without STAT= the
    // historical replace-in-place behaviour stands.
    //
    // Whether the object is ALLOCATABLE or a POINTER is not asked here, and
    // does not need to be: the standard makes a re-ALLOCATE an error
    // condition for the ALLOCATABLE attribute alone, and this runtime cannot
    // tell the two apart (the comment below states the measurement).  A
    // POINTER only reaches the reporting path when the program's own
    // ALLOCATE statement carries STAT=, and reporting an error condition
    // there is the conservative answer rather than a silently accepted
    // re-allocation.
    //
    // The new element is built BEFORE the old one is released: for a
    // derived type whose default constructor can throw, ``delete`` then
    // ``new`` would leave ``ptr_`` pointing at freed storage, and the next
    // ``deallocate()`` would free it a second time.
    int resize() {
        // NO already-allocated error condition: this container IS the F90
        // POINTER form, and ALLOCATE of an object that is already ASSOCIATED
        // is not an error condition (F2018 7.5.6.3 — measured: gfortran 13
        // and ifx 2021 both report STAT = 0 for the second ALLOCATE of a
        // pointer, where the same program's ALLOCATABLE reports a positive
        // value).  The array half of the same form states this rule in
        // ``ptr_array::resize``; this one copied ALLOCATABLE's rule instead,
        // so the second ``allocate(e, stat=ios)`` set ``ios`` non-zero and
        // the program's own sign test failed (measured:
        // gap_allocate_pointer_stat's "again ok = 0").
        T* fresh = scalar_new<T>();
        scalar_delete(ptr_);
        ptr_ = fresh;
        return 0;
    }

    // ALLOCATE(e) where the DECLARATION says ALLOCATABLE.  The container is
    // the same object a POINTER uses (``resize`` above), so which rule
    // applies is not a property of the type — the statement states it.  With
    // the ATTRIBUTE, a re-ALLOCATE of an object that already holds storage
    // IS an error condition (F2018 7.5.6.3), and a statement carrying STAT=
    // reports it through the same channel ``arr::resize`` /
    // ``fortran_array`` use, leaving the object exactly as it was; the
    // reference compiler answers 5014 for gfortran and 151 for ifx, which is
    // ``alloc_stat_already_allocated``'s own per-ABI value.
    int resize_alloc() {
        if (alloc_stat_has_stat && ptr_ != nullptr)
            return alloc_stat_already_allocated;
        return resize();
    }

    // ALLOCATE(p) where *p* is a POINTER: the statement has no error
    // condition for an already-associated pointer (F2018 9.7.1), and the
    // PREVIOUS target stays allocated — it merely becomes unreachable
    // through this pointer, while any other pointer still designating it
    // must keep working (measured: gap_dg_select_type_4, whose list holds a
    // pointer to every node while the program re-ALLOCATEs the same one).
    // Releasing it here invalidated exactly those associations, so this
    // entry point allocates WITHOUT touching the old target.
    int resize_ptr() {
        ptr_ = scalar_new<T>();
        return 0;
    }

    // ALLOCATE(CHARACTER(LEN=n) :: e) — the deferred-length CHARACTER form,
    // where the statement supplies the declared LENGTH as well as the
    // storage.  The element type states that constructor (``fstring_dyn``
    // does: ``explicit fstring_dyn(size_t n)``); a type that does not is not
    // a deferred-length CHARACTER and has no such ALLOCATE, so the overload
    // is simply not viable for it.
    //
    // The already-allocated condition is the same one ``resize()`` states;
    // the old element is built-before-released for the same reason.
    // The "is the element constructed from a length" test sits in the BODY,
    // not in the signature: a signature-level trait is evaluated when the
    // CLASS is instantiated, and the descriptor's element type is often a
    // struct with no such constructor at all (measured: gap_dg_pr55330).
    template<typename I>
    int resize(I n) {
        static_assert(std::is_constructible_v<T, std::size_t>,
                      "ALLOCATE(CHARACTER(LEN=n) :: x) needs an element type "
                      "constructed from a length");
        // Same rule as ``resize()`` above: a POINTER's re-ALLOCATE is not
        // an error condition (F2018 7.5.6.3).
        T* fresh = scalar_new<T>(static_cast<std::size_t>(n));
        scalar_delete(ptr_);
        ptr_ = fresh;
        return 0;
    }

    // DEALLOCATE(e) — release the target and return to the unallocated
    // state, which is what makes ``allocated(e)`` false afterwards.
    //
    // Returns the Fortran allocation status (F2018 9.7.3.3): DEALLOCATE of an
    // object that is NOT allocated is an error condition, and with ``STAT=``
    // the variable takes a POSITIVE value while nothing else changes.  The
    // caller's ``STAT=`` assignment reads this return value, so a void entry
    // point cannot state it (the historical ``ierr = 0`` reported success for
    // the unallocated case too — measured: gap_dg_allocatable_scalar_6).
    int deallocate() {
        const bool was = (ptr_ != nullptr);
        scalar_delete(ptr_);
        ptr_ = nullptr;
        return was ? 0 : 1;
    }

    // Unified pointer association query (mirrors fortran_array / ptr_array).
    bool is_associated() const noexcept { return ptr_ != nullptr; }

    // NULLIFY(p) — disassociate without releasing anything, so a pointer
    // that was bound to someone else's storage (``p => t``) never frees
    // it.
    void nullify() { ptr_ = nullptr; }

    // Comparison with nullptr (for NULLIFY checks)
    bool operator==(std::nullptr_t) const { return ptr_ == nullptr; }
    bool operator!=(std::nullptr_t) const { return ptr_ != nullptr; }
};

static_assert(sizeof(scalar_ptr<double>) == sizeof(double*),
              "scalar_ptr must be one pointer wide: a scalar ALLOCATABLE/POINTER "
              "component is a single data pointer in the native record layout");

// ── scalar_ptr<T> comparisons against a VALUE ───────────────────
//
// A POINTER in an expression denotes its TARGET's value (F2018 10.1.4.1), so
// ``p /= 7`` compares the pointee, exactly as ``operator T&()`` reads it
// everywhere else.  That conversion cannot deliver the comparison on its own:
// a pointee whose comparison is a MEMBER operator (``fstring``) is never
// looked up from a wrapped left operand, and the built-in operators need
// arithmetic or pointer operands.  Measured: ``x%a /= "c"`` on
// ``character, pointer :: a`` — a ``scalar_ptr<fstring<1>>`` — had no
// ``operator!=`` at all; once these exist, ``scalar_ptr<int> != 7`` was
// AMBIGUOUS between them, the built-in, and a second copy of this same set
// that lived in common.h.  This is the ONE set: the value accessor belongs to
// the container that holds the pointer, beside ``operator T&()``.
//
// The other operand excludes a ``scalar_ptr`` (two descriptors compare through
// ``operator T&()`` instead of recursing here) and ``nullptr_t`` (the member
// overloads above state a null test, which is about the POINTER, not its
// value).  Only ``==`` and ``!=`` are defined: a pointer's value comparison is
// the pointee's, and every other operator already reaches it by conversion.
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_scalar_ptr<typename std::decay<U>::type>::value &&
             !std::is_same_v<typename std::decay<U>::type, std::nullptr_t>>>
inline auto operator==(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) == b) {
    return static_cast<const T&>(a) == b;
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_scalar_ptr<typename std::decay<U>::type>::value &&
             !std::is_same_v<typename std::decay<U>::type, std::nullptr_t>>>
inline auto operator==(const U& a, const scalar_ptr<T>& b)
    -> decltype(a == static_cast<const T&>(b)) {
    return a == static_cast<const T&>(b);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_scalar_ptr<typename std::decay<U>::type>::value &&
             !std::is_same_v<typename std::decay<U>::type, std::nullptr_t>>>
inline auto operator!=(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) != b) {
    return static_cast<const T&>(a) != b;
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_scalar_ptr<typename std::decay<U>::type>::value &&
             !std::is_same_v<typename std::decay<U>::type, std::nullptr_t>>>
inline auto operator!=(const U& a, const scalar_ptr<T>& b)
    -> decltype(a != static_cast<const T&>(b)) {
    return a != static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator==(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) == static_cast<const U&>(b)) {
    return static_cast<const T&>(a) == static_cast<const U&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator!=(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) != static_cast<const U&>(b)) {
    return static_cast<const T&>(a) != static_cast<const U&>(b);
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator<(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) < b) {
    return static_cast<const T&>(a) < b;
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator<(const U& a, const scalar_ptr<T>& b)
    -> decltype(a < static_cast<const T&>(b)) {
    return a < static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator<=(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) <= b) {
    return static_cast<const T&>(a) <= b;
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator<=(const U& a, const scalar_ptr<T>& b)
    -> decltype(a <= static_cast<const T&>(b)) {
    return a <= static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator>(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) > b) {
    return static_cast<const T&>(a) > b;
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator>(const U& a, const scalar_ptr<T>& b)
    -> decltype(a > static_cast<const T&>(b)) {
    return a > static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator>=(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) >= b) {
    return static_cast<const T&>(a) >= b;
}
template<typename T, typename U,
         std::enable_if_t<
             is_f2c_char_scalar_v<T> &&
             !is_scalar_ptr<std::decay_t<U>>::value &&
             !std::is_same_v<std::decay_t<U>, std::nullptr_t>, int> = 0>
inline auto operator>=(const U& a, const scalar_ptr<T>& b)
    -> decltype(a >= static_cast<const T&>(b)) {
    return a >= static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator<(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) < static_cast<const U&>(b)) {
    return static_cast<const T&>(a) < static_cast<const U&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator<=(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) <= static_cast<const U&>(b)) {
    return static_cast<const T&>(a) <= static_cast<const U&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator>(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) > static_cast<const U&>(b)) {
    return static_cast<const T&>(a) > static_cast<const U&>(b);
}
template<typename T, typename U,
         std::enable_if_t<is_f2c_char_scalar_v<T> || is_f2c_char_scalar_v<U>, int> = 0>
inline auto operator>=(const scalar_ptr<T>& a, const scalar_ptr<U>& b)
    -> decltype(static_cast<const T&>(a) >= static_cast<const U&>(b)) {
    return static_cast<const T&>(a) >= static_cast<const U&>(b);
}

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
