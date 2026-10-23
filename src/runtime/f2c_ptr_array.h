// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran F90 POINTER array wrapper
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
#include "f2c_null.h"
#include <cstddef>
#include <cassert>
#include <algorithm>
#include <new>        // for std::nothrow
#include <initializer_list>
#include <stdexcept>

namespace f2c {

template<typename T, int N> struct arr;
template<typename T, int N> class arrs_section;   // array_v2.h
struct all_bound;    // array_v2.h: the open-bound section tags
struct upto_bound;
struct from_bound;
// The whole-array PART REFERENCE (``x%c`` over an array of derived type),
// defined in part_ref.h.  Forward-declared here so the pointer-array binding
// below can name it; the definition is written in part_ref.h, where the view
// is complete (the same arrangement ``to_arr`` uses).
template<typename Base, typename Acc> struct part_ref_view;

// The pointer-array SECTION (``p({lo, hi[, st]})``).  Declared here, beside
// the class that produces it, and DEFINED in array_v2.h where ``arr`` and the
// section-count rule are complete — the one rule for how many elements a
// section subscript denotes (``section_count``) lives there, and this header
// is included before it.
// ``lo``/``hi``/``st`` are expressed in the POINTER's own elements, and
// ``es`` is the number of raw storage elements one such step covers — the
// association's stride (1 for every contiguous pointer, so the parameter is
// inert there).  The bounds are resolved once, in pointer elements, and the
// storage walk multiplies by ``es``: ``p => a(1:9:2)`` makes ``p(2:)`` the
// pointer's elements 2..5, which are ``a``'s 3rd, 5th, 7th and 9th.
template<typename T>
f2c::arr<T, 1> ptr_array_section(T* base, std::size_t size,
                                 int lo, int hi, int st, int lb = 1,
                                 int es = 1);


// Rank a descriptor-shaped binding target states, or 0 when it states none.
// ``_f2c_rank`` is the constant every array representation carries; a type
// without it is treated as flat rather than assumed to have one.
template<typename A, typename = void>
struct _ptr_array_rank : std::integral_constant<int, 0> {};
template<typename A>
struct _ptr_array_rank<A, std::void_t<decltype(A::_f2c_rank)>>
    : std::integral_constant<int, A::_f2c_rank> {};
template<typename A>
inline constexpr int _rank_of() { return _ptr_array_rank<std::decay_t<A>>::value; }

// The NULL() sentinel (defined in common.h, after this header); see the
// constructor below for why the descriptor names it directly.
struct null_ptr_t;

template<typename T>
struct ptr_array {
    // The element type, stated as every array-shaped operand in the runtime
    // states it: a POINTER array IS an array to Fortran, so a consumer that
    // must name its element (the implied-DO's materialization takes the
    // generator's leaf type) reads the same member it reads on ``arr``
    // (measured: gap_dg_array_constructor_9's ``(/(gen(i), i=1,order)/)``).
    using value_type = T;
    T* data_ = nullptr;
    std::size_t size_ = 0;
    // Lower bound of dimension 1.  ALLOCATE(p(lo:hi)) keeps ``lo`` as the
    // pointer's own bound (F2018 9.7.1.2), and every access below is
    // ``data_[(i - lb_) * stride_]``; a fresh association resets it to 1.
    int lb_ = 1;
    // FLAT element stride of the association — the distance between
    // consecutive elements of the object the pointer designates.
    //
    // A POINTER may be associated with an array SECTION whose elements are
    // not adjacent (F2018 9.7.1 R927: ``p => a(1:9:2)``), and the
    // association then denotes every second element of ``a`` — exactly what
    // the reference compiler keeps (``-fdump-tree-original`` records the
    // section's stride in the descriptor; ``size(p)`` is 5 and
    // ``is_contiguous(p)`` is false for that association).  This container
    // stored only a base pointer and a length, so every strided association
    // was REFUSED at the call site (the loud guard this field replaces) —
    // the representation, not the program, was the limit.
    //
    // 1 for every contiguous association (a whole array, an allocation, a
    // contiguous section), which is what makes the field inert everywhere
    // else.  It applies to the FLAT (column-major) walk: a rank-N
    // association is materialized before it is bound, so only a rank-1
    // association ever sets it.
    int stride_ = 1;
    // Per-dimension lower bounds, for a rank-N association.  A pointer's
    // bounds ARE its target's (F2018 9.7.1.2), and a target declared
    // ``b(-5:5, 10:20, 0:3)`` states one per dimension — recording only
    // dimension 1 answered LBOUND(p, 2) with dimension 1's bound
    // (measured: gap_dg_pointer_assign_4's ``multdim``, which checks all
    // three).  ``lbs_`` is read through ``lbound(d)`` and the indexing
    // below; ``lb_`` remains the dimension-1 answer every flat site reads.
    int lbs_[7] = {1, 1, 1, 1, 1, 1, 1};
    // ASSOCIATION STATUS — a fact of its own, not ``data_ != nullptr``.
    //
    // F2018 16.9.160 p1: a pointer is associated when its target is a
    // zero-SIZED object too, and such an object has no element address.  A
    // pointer bound to ``integer, target :: a(2,0)`` therefore has a null
    // ``data_`` while being associated, and reading the pointer's value to
    // answer the inquiry reported it disassociated (measured:
    // gap_dg_associated_5's ``ptr => ILA1`` with ILA1(2, 4:3), and
    // gap_dg_associated_2's ``a(2,0,2)``).
    bool assoc_ = false;
    bool owns_ = false;   // true only when ``resize`` allocated the storage.
                          // ``data_`` may point at someone else's storage
                          // (``p => t`` / ``p => arr``), and freeing that is
                          // the very bug the explicit-DEALLOCATE rule
                          // exists to prevent.
    // ── Multi-dimensional SHAPE of the current association ────────
    // A POINTER dummy declared ``integer, dimension(:,:), pointer`` denotes a
    // RANK-2 object, and a descriptor built from it must carry both extents:
    // Flat ``size_`` alone makes every descriptor site answer
    // ``extent(1) == 0``, and the callee then indexes shift(j,k) off the end
    // (measured: gap_dg_eoshift_5's ``shift(s2,s3)`` segfaulted on a
    // descriptor of {1200, 0}).  ``ndim_ == 0`` means "shape not recorded" and
    // falls back to the flat rank-1 answer, so nothing else changes.
    int ndim_ = 0;
    int ext_[7] = {0, 0, 0, 0, 0, 0, 0};

    ptr_array() = default;
    ptr_array(T* data, std::size_t sz) : data_(data), size_(sz) {}
    // ``p => NULL()`` — the declaration's initializer, and a pointer
    // assignment's disassociating right-hand side.  ``scalar_ptr`` states the
    // same pair; a pointer ARRAY needs it too, or the declaration that
    // initializes it (``integer, pointer :: pa(:) => NULL()``) has no
    // constructor and no libstdc++ conversion covers a braced null sentinel
    // (measured: gap_dg_optional_absent_1 and three siblings).
    ptr_array(null_ptr_t) {}
    ptr_array& operator=(null_ptr_t) { this->nullify(); return *this; }

    // Destructor does NOT auto-free — Fortran POINTER semantics require
    // explicit DEALLOCATE. Owned memory is managed via resize()/deallocate().

    T* data() { return data_; }
    const T* data() const { return data_; }
    std::size_t size() const { return size_; }
    // The association's flat element stride (1 unless the pointer designates
    // a stepped SECTION).  Exposed because ``data()`` names the FIRST
    // element's address, not a contiguous run: a consumer that copies
    // ``size()`` elements from ``data()`` — unformatted I/O — would take the
    // elements between them instead.  Asked here, every such consumer makes
    // the same decision ``flat_elem`` does.
    int elem_stride() const { return stride_; }
    // IS_CONTIGUOUS's answer for the object this pointer designates
    // (F2018 16.9.96).  A whole association is one dense run exactly when
    // its elements are adjacent — the same fact ``elem_stride`` states for
    // the I/O path — so ``p => a(1:9:2)`` is not contiguous and a fresh
    // allocation is.
    bool contiguous() const { return stride_ == 1; }
    // ── Bounds, for the LBOUND/UBOUND inquiries ───────────────────────
    // A pointer array's own bounds are the ones its allocation/target gave
    // it.  This representation records only the element COUNT, so the
    // bound it can state is the 1-based span it addresses (``p(i)`` is
    // ``data_[i - 1]``).  ``f2c::lbound`` / ``f2c::ubound`` are written
    // against exactly this pair (extent + lbound, the latter beside
    // ``extent`` below), so a deferred-shape base answers a section bound
    // at RUN time instead of refusing it at lowering time.
    int lbound(int d = 0) const {
        if (d > 0 && ndim_ > 0 && d < ndim_) return lbs_[d];
        return lb_;
    }

    // ALLOCATE(p(lo:hi)) / a declared bound: ``set_lbound(dim, lo)``.
    // ``dim`` is ZERO-BASED, the convention every other container here uses
    // (``arr::_lb[dim]``, ``fortran_array::set_lbound(dim, ...)``) and the
    // one the emitter's declaration path (``emitter._emit_var_decl``) and the
    // ALLOCATE lowering pass — ``enumerate(lbs)`` and a 0-based ``dim``.
    // Reading it as 1-based silently DROPPED dimension 1's bound (the call
    // ``set_lbound(0, -1)`` matched neither arm), so an ALLOCATE with a
    // non-unity lower bound left ``lb_`` at 1: ``allocate(t(-1:5))`` then
    // answered ``lbound(t) == 1`` and indexed one element off (measured:
    // gap_dg_PR85868A's ``call p(t, e(1))`` — ``a(1)`` read ``t(0)``).
    void set_lbound(int d, int v) {
        if (d >= 0 && d < 7) {
            lbs_[d] = v;
            if (d == 0) lb_ = v;
        }
    }

    T& flat_elem(std::size_t i) {
        assert(data_ != nullptr || size_ == 0);
        return data_[i * static_cast<std::size_t>(stride_)];
    }
    const T& flat_elem(std::size_t i) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[i * static_cast<std::size_t>(stride_)];
    }

    // Fortran 1-based () indexing
    // Collapse a Fortran subscript list to a flat element index.  The
    // extents come from the recorded shape, so a rank-N pointer indexes
    // column-major exactly as ``operator()(i, j)`` does: ``i1`` advances one
    // element, ``i2`` one extent(0), and so on.
    template<typename... Rest>
    std::size_t _flat_index(int i, int j, int k, Rest... rest) const {
        const int subs[sizeof...(Rest) + 3] = {i, j, k, static_cast<int>(rest)...};
        constexpr int n = static_cast<int>(sizeof...(Rest)) + 3;
        std::size_t idx = static_cast<std::size_t>(subs[0] - lb_);
        int stride = extent(0);
        for (int d = 1; d < n; ++d) {
            idx += static_cast<std::size_t>(subs[d] - lbound(d)) *
                   static_cast<std::size_t>(stride);
            stride *= extent(d);
        }
        return idx;
    }

    T& operator()(int i) {
        assert(data_ != nullptr || size_ == 0);
        return data_[(i - lb_) * stride_];
    }
    const T& operator()(int i) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[(i - lb_) * stride_];
    }

    // Rank-2 indexing ``p(i, j)`` — COLUMN-major, the Fortran order every
    // other array shape in this runtime stores (F2018 9.5.3.3): the first
    // subscript varies fastest.  The extents come from the recorded shape,
    // which the rank-2 ALLOCATE above sets; dimension 1 keeps ``lb_`` as its
    // lower bound and the higher dimensions are 1-based (this container
    // records one lower bound, exactly as its declaration does).
    T& operator()(int i, int j) {
        assert(data_ != nullptr || size_ == 0);
        return data_[((i - lb_) + (j - lbound(1)) * extent(0)) *
                     stride_];
    }
    const T& operator()(int i, int j) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[((i - lb_) + (j - lbound(1)) * extent(0)) *
                     stride_];
    }

    // Rank 3+ indexing — the same column-major rule (first subscript varies
    // fastest), folded over the recorded extents.  A POINTER dummy may be
    // declared at any rank (``complex, dimension(:,:,:), pointer :: work``),
    // and the two fixed overloads above stopped at rank 2, so a rank-3
    // reference emitted ``p(i, j, k)`` against a container with no such
    // operator (measured: gap_dg_pointer_intent_6).  The first dimension's
    // recorded lower bound is ``lb_``; the higher ones are 1-based, exactly
    // as the rank-2 overload states.
    template<typename... Rest>
    T& operator()(int i, int j, int k, Rest... rest) {
        assert(data_ != nullptr || size_ == 0);
        return data_[_flat_index(i, j, k, rest...) *
                     static_cast<std::size_t>(stride_)];
    }
    template<typename... Rest>
    const T& operator()(int i, int j, int k, Rest... rest) const {
        assert(data_ != nullptr || size_ == 0);
        return data_[_flat_index(i, j, k, rest...) *
                     static_cast<std::size_t>(stride_)];
    }

    // Section notation over the pointer-array view: ``p({2, 3})`` is the
    // Fortran ``p(2:3)``.  This type is what a POINTER/allocatable alias
    // binds to, so the same section a real array accepts has to work here —
    // the emitter writes braces for every array shape.  A section is a
    // non-owning f2c::arr over the same storage, so it reads and writes the
    // pointee exactly as ``p(i)`` does.
    //
    // A STEPPED section ``p({lo, hi, st})`` (the ``p(::st)`` spelling whose
    // bounds a deferred-shape base can only state at run time) is not a
    // contiguous run: the elements it denotes are ``section_count`` values
    // ``st`` apart.  One exception to the non-owning rule, stated by the
    // standard rather than chosen here: a non-contiguous section used as a
    // VALUE / passed as an actual is associated through a TEMPORARY
    // (F2018 15.5.5.2, the same copy-in a slice of any other array gets), so
    // the stepped form materializes it — ``arr::slice_stride``'s own walk,
    // which is the one implementation of "every step-th element".
    f2c::arr<T, 1> operator()(std::initializer_list<int> il) {
        return _section(il, false);
    }
    f2c::arr<T, 1> operator()(std::initializer_list<int> il) const {
        return _section(il, true);
    }

    f2c::arr<T, 1> _section(std::initializer_list<int> il, bool as_const) const {
        auto it = il.begin();
        int lo = il.size() >= 1 ? it[0] : 1;
        int hi = il.size() >= 2 ? it[1] : lo;
        int st = il.size() >= 3 && it[2] ? it[2] : 1;
        T* base = as_const ? const_cast<T*>(data_) : data_;
        // ``st`` stays in the pointer's own elements; the association's
        // stride is the raw-element scale the section walk applies, so
        // ``p => a(1:9:2)`` then ``p(2:4:2)`` composes without either one
        // having to know the other's units.
        return ptr_array_section<T>(base, size_, lo, hi, st, lb_, stride_);
    }

    // The OPEN-BOUND tags (``p(:)`` / ``p(:hi)`` / ``p(lo:)``): only the array
    // knows the elided bound, so it is resolved here against this object's own
    // span — the same contract the emitter's section notation has for every
    // array type (``f2c::sec::all`` / ``upto`` / ``from``).  Defined in
    // array_v2.h beside those tag types, which this header is included before.
    // The tag TYPES are named directly (not deduced): array_v2.h declares
    // them, and this header is included before it, so a deduced
    // ``_is_open_tag<Tag>`` trait is not usable here.  They are a closed,
    // documented family of three — the section machinery's own vocabulary —
    // and the runtime this mirrors resolves each against the array's bounds.
    f2c::arr<T, 1> operator()(all_bound) const;
    f2c::arr<T, 1> operator()(upto_bound t) const;
    f2c::arr<T, 1> operator()(from_bound t) const;

    // ── Rank-N section notation: p({lo,hi}, {lo,hi}...) ─────────────
    // A pointer array is a rank-N object when its allocation recorded a
    // shape, and the same brace subscript a plain array accepts has to work
    // on it — the emitter writes braces for EVERY array shape.  The arity is
    // the section's rank (F2018 9.5.3.2), and the result is the same lazy
    // section handle ``arr`` produces, over this pointer's storage.
    //
    // The slots are written exactly as ``arr``'s are: a braced bound pair is
    // ``std::initializer_list<int>`` (a braced-init-list does not take part
    // in template argument deduction, so that type is spelled out), and
    // every other slot is DEDUCED — a fixed subscript (int) or an open-bound
    // tag.  One overload per combination, as in ``arr``; the arities used by
    // the corpora are 1 (already above), 2 and 3.
    //
    // Defined in array_v2.h, where ``arrs_section`` and the section scan are
    // complete — the same arrangement the open-bound tags above use.
    f2c::arrs_section<T, 2> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2) const;
    template<typename A2>
    f2c::arrs_section<T, 2> operator()(std::initializer_list<int> x1,
                                       A2 x2) const;
    template<typename A1>
    f2c::arrs_section<T, 2> operator()(A1 x1,
                                       std::initializer_list<int> x2) const;
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3) const;
    template<typename A3>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1,
                                       std::initializer_list<int> x2,
                                       A3 x3) const;
    template<typename A2>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1, A2 x2,
                                       std::initializer_list<int> x3) const;
    template<typename A1>
    f2c::arrs_section<T, 3> operator()(A1 x1,
                                       std::initializer_list<int> x2,
                                       std::initializer_list<int> x3) const;
    template<typename A2, typename A3>
    f2c::arrs_section<T, 3> operator()(std::initializer_list<int> x1, A2 x2,
                                       A3 x3) const;
    template<typename A1, typename A3>
    f2c::arrs_section<T, 3> operator()(A1 x1,
                                       std::initializer_list<int> x2,
                                       A3 x3) const;
    template<typename A1, typename A2>
    f2c::arrs_section<T, 3> operator()(A1 x1, A2 x2,
                                       std::initializer_list<int> x3) const;

    T* begin() { return data_; }
    T* end() { return data_ + size_; }
    const T* begin() const { return data_; }
    const T* end() const { return data_ + size_; }

    // Fortran SCALAR assignment: p = 0.0  →  broadcast over the elements.
    //
    // Intrinsic assignment (F2018 10.2.1.3) writes the VALUE into the
    // existing object; for a POINTER it never re-associates the pointer, so
    // this fills the elements the pointer ALREADY HAS and allocates nothing.
    // A scalar is conformable with any shape, so it reaches every element —
    // the whole array, not just the first.
    //
    // The elements are the ones the pointer currently holds.  A
    // DISASSOCIATED (or zero-length) pointer has none to write, and
    // referencing one is not conforming Fortran — gfortran itself faults on
    // it.  Guarding on ``size_`` rather than dereferencing ``data_`` keeps
    // the write a no-op there, the same safe sink ``operator()`` and
    // ``flat_elem`` document for the accesses Fortran leaves undefined; it
    // is deliberately NOT asserted by a test, since the reference program
    // cannot state that case either.
    //
    // The constraint admits only the ELEMENT type (and what converts to it,
    // via the implicit conversion of ``v``): a scalar of an incompatible type
    // resolves elsewhere and is a loud build failure, not a silent
    // reinterpretation.
    ptr_array& operator=(const T& v) {
        for (std::size_t i = 0; i < size_; ++i) flat_elem(i) = v;
        return *this;
    }

    // The runtime's ONE array-value materialization hook (``to_arr()``),
    // mirroring every other array-shaped operand (``arr``, a section, a
    // native descriptor view).  A POINTER array IS an array, and a reader
    // that asks "is this operand an array value" — the whole-array
    // assignment's exclusion, the element-wise operators, the section
    // machinery — asks exactly this member.  Without it a pointer-valued
    // FUNCTION result (``character(len=len(self)), pointer :: res(:)``)
    // was classified as a SCALAR and the whole-array assignment tried to
    // broadcast it into one element (measured:
    // gap_dg_auto_pointer_array_result_1).  Defined in array_v2.h, where
    // ``arr`` is complete — the same arrangement the section accessor above
    // uses.
    f2c::arr<T, 1> to_arr() const;

    // The container's own RANK — the constant every array-shaped type states
    // (``arr``, ``fortran_array``, a section), so a helper that must answer
    // "what rank is this operand" has one spelling for all of them.
    static constexpr int _f2c_rank = 1;

    // Fortran array constructor assignment: p = {1.0, 2.0, 3.0}
    ptr_array& operator=(std::initializer_list<T> il) {
        if (owns_) delete[] data_;
        size_ = il.size();
        data_ = new (std::nothrow) T[size_]();
        assoc_ = true;
        owns_ = data_ != nullptr;
        if (data_) {
            std::copy(il.begin(), il.end(), data_);
        }
        return *this;
    }

    // Intrinsic assignment from any array VALUE (F2018 10.2.1.3).  A
    // POINTER statement never re-associates here: the assignment writes the
    // pointer's ELEMENTS, which is the same rule ``operator=(const T&)``
    // above follows for a scalar.  The value's own materialization
    // (``to_arr()``) is the one hook every array-shaped operand provides,
    // so one overload serves a section, a descriptor view and the flat
    // CHARACTER view a deferred-length result is written through — the last
    // of which had no candidate at all (measured:
    // gap_dg_auto_pointer_array_result_1's ``res = self`` with a
    // ``character(len=len(self)), pointer :: res(:)`` result).
    //
    // The shape comes from the EXISTING association.  An ASSOCIATED pointer
    // (``data_ != nullptr``) already designates storage — its own allocation
    // or someone else's, ``owns_`` says which — and intrinsic assignment
    // writes THAT storage in place: re-associating it here would make the
    // write land in a fresh buffer and leave the target untouched (measured:
    // gap_dg_pointer_assign_15's ``array1d => solution%x`` followed by an
    // assignment read back the component's old values).  Only a
    // DISASSOCIATED pointer (or one whose extent the value exceeds) takes
    // new storage; Fortran requires conformability for the in-place case.
    template<typename V,
             typename = decltype(std::declval<const V&>().to_arr())>
    ptr_array& operator=(const V& v) {
        assign_elements(v.to_arr());
        return *this;
    }

    // Fortran intrinsic assignment to a POINTER object whose value is
    // ITSELF a ``ptr_array`` (``a%vect = b%vect`` for two pointer
    // components).  It cannot ride ``operator=``: the implicitly-declared
    // copy assignment is an exact match and would copy the members verbatim
    // — ``data_``, ``size_``, ``owns_`` — ALIASING the source's buffer
    // instead of writing the target this pointer designates (F2018 10.2.1.3,
    // 7.4.1.3).  Nor may the copy assignment be replaced to mean this: a
    // DERIVED-TYPE intrinsic assignment pointer-associates each pointer
    // component (F2018 10.2.1.3), which IS memberwise copy, so the two
    // Fortran statements need two different C++ forms and lowering picks
    // this one where the statement is an assignment to a pointer object
    // (measured: gap_dg_where_operator_assign_1's ``a1%vect = a2%vect`` in
    // an ELEMENTAL subroutine bound over ``pv(i)%vect => ia(2i-1:2i)`` left
    // ``ia`` at zero).
    void assign_elements(const ptr_array& v);

    // Element write into the CURRENT association (the value form; defined in
    // array_v2.h, where ``arr`` is complete).
    //
    // The VALUE's element type is a template parameter, not ``T``: intrinsic
    // assignment CONVERTS element by element (F2018 10.2.1.3), so
    // ``real, pointer :: p(:); p = (/1,2,3,4,5/)`` — an INTEGER constructor —
    // is legal Fortran and must write ``f2c_r4`` elements.  Fixing the
    // parameter at ``T`` made every such assignment a build failure
    // (measured: f90_pointer_allocate's ``p = (/1,2,3,4,5/)``).
    // ANY rank: intrinsic assignment writes the elements the pointer holds,
    // in FLAT column-major order, and the shapes conform (Fortran rejects a
    // mismatched assignment), so the rank only enters the source's type.
    // Measured (gfortran.dg/reshape-alloc.f90: ``integer, pointer :: resh(:,:)``
    // assigned a rank-2 RESHAPE result had no candidate at all).
    template<typename U, int M>
    void assign_elements(const arr<U, M>& a);

    // Alias to [first, last) — non-owning view
    void assign(T* first, T* last) {
        data_ = first;
        size_ = last - first;
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        lb_ = 1;
        for (int k = 0; k < 7; ++k) lbs_[k] = 1;
    }

    // Alias count elements (compatibility with codegen fallback)
    void assign(std::size_t count, const T& val) {
        data_ = nullptr;
        size_ = count;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
    }

    // ALLOCATE: allocate heap memory (mimics Fortran ALLOCATE).  Returns the
    // Fortran allocation STATUS — the value the ALLOCATE statement's STAT
    // variable receives (see ``arr::resize``); a void entry point does not
    // compile once the statement assigns it.
    //
    // NO already-allocated error condition here, unlike ``arr::resize``: this
    // container IS the F90 POINTER form, and ALLOCATE of an object that is
    // already ASSOCIATED is not an error condition (F2018 7.5.6.3 — measured:
    // gfortran 13 and ifx 2021 both report STAT = 0 for the second ALLOCATE of
    // a pointer, where the same program's ALLOCATABLE reports a positive
    // value).  The old storage is released and replaced, as before.
    int resize(std::size_t n) {
        if (owns_) delete[] data_;
        data_ = new (std::nothrow) T[n]();
        size_ = data_ ? n : 0;
        assoc_ = true;
        owns_ = data_ != nullptr;
        stride_ = 1;   // fresh storage is contiguous
        lb_ = 1;   // a fresh allocation has the default lower bound
        for (int k = 0; k < 7; ++k) lbs_[k] = 1;
        return owns_ ? 0 : 1;
    }

    // ALLOCATE(CHARACTER(LEN=<n>) :: p(m)) — the type-spec's ELEMENT length,
    // applied to the elements the association already holds.  The pointer-array
    // face of ``arr::resize_each`` / the descriptor mirror's: ``resize`` sizes
    // the association, this sets every element's declared length (the element
    // type provides ``resize(n)``, e.g. ``f2c::fstring_dyn``).  A pointer
    // association may be strided, so the walk goes through ``flat_elem`` — the
    // same element addressing every other operation here uses.
    void resize_each(std::size_t n) {
        for (std::size_t i = 0; i < size_; ++i) flat_elem(i).resize(n);
    }

    // ALLOCATE(p, SOURCE=x / MOLD=x) — the pointer takes *a*'s shape
    // (F2018 9.7.1.2).  The member the free ``f2c::resize_like`` forwards to,
    // beside ``arr``'s and the descriptor mirror's own.  The extents come from
    // the operand's MATERIALIZATION — the one hook every array-shaped operand
    // provides (a section has no ``dims()`` of its own) — while the operand's
    // RANK is recorded with the shape when it states one (``_f2c_rank``): a
    // rank-N association sized only flat answers ``extent(k) == 0`` for k > 0,
    // and a later section or descriptor built from it addresses nothing.
    template<typename A,
             typename = decltype(std::declval<const A&>().to_arr())>
    int resize_like(const A& a) {
        const auto av = a.to_arr();
        constexpr int _sr = _rank_of<A>();
        int e[7] = {0, 0, 0, 0, 0, 0, 0};
        std::size_t n = 1;
        if constexpr (_sr > 0) {
            for (int k = 0; k < _sr && k < 7; ++k) {
                e[k] = static_cast<int>(a.extent(k));
                n *= static_cast<std::size_t>(e[k] > 0 ? e[k] : 0);
            }
        } else {
            e[0] = av.capacity();
            n = static_cast<std::size_t>(e[0] > 0 ? e[0] : 0);
        }
        const int st = resize(n);
        set_shape(_sr > 0 ? _sr : 1, e);
        return st;
    }

    // ALLOCATE(p(d0, d1, ...)) — the RANK-N form.  The statement states one
    // extent per dimension (``_shape_resize`` emits them positionally), and
    // the object is a rank-N pointer, so the storage is their product and the
    // SHAPE must be recorded: without it ``extent(k)`` answers 0 for every
    // k > 0, and a section or descriptor built over the pointer addresses
    // nothing (measured: gap_dg_is_contiguous_1's ``b(1:i*2,1:j)``).
    // ``resize(n)`` above stays the rank-1 entry point (it leaves ``ndim_``
    // flat, which ``extent`` already answers as the element count).
    template<typename... Dims>
    int resize(int d0, int d1, Dims... rest) {
        const int e[7] = {d0, d1, static_cast<int>(rest)...};
        const int r = 2 + static_cast<int>(sizeof...(rest));
        std::size_t n = 1;
        for (int k = 0; k < r; ++k)
            n *= static_cast<std::size_t>(e[k] > 0 ? e[k] : 0);
        const int st = resize(n);
        set_shape(r, e);
        return st;
    }

    // Reset to disassociated state (no ownership to release — see deallocate)
    void clear() {
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
    }

    // Fortran DEALLOCATE — frees only what ``resize`` allocated.  A pointer
    // bound to someone else's storage (``p => t``) disassociates without
    // releasing it: freeing a target the program did not allocate is the
    // illegal program Fortran's own rule excludes, and doing it here would
    // corrupt the heap instead of failing visibly.
    // Returns the Fortran status (F2018 9.7.3.3): nonzero when the pointer
    // was not associated, which ``STAT=`` reports.
    int deallocate() {
        // F2018 9.7.3.3: DEALLOCATE disassociates the pointer, so the
        // reported status is the association's — never ``data_ != nullptr``
        // (a zero-sized association is associated with no address).
        const bool was = assoc_;
        if (owns_) delete[] data_;
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
        return was ? 0 : 1;
    }

    // Fortran F90 pointer assignment: p => target  →  p.bind_to(target)
    void bind_to(T& target) {
        data_ = &target;
        size_ = 1;
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
    }

    // Fortran array pointer to array: p => arr  →  p.bind_to(arr)
    template<int N>
    void bind_to(arr<T, N>& target) {
        data_ = target.data();
        size_ = static_cast<std::size_t>(target.capacity());
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        // F2018 9.7.1.2: a whole-array target gives the pointer the TARGET's
        // bounds, so ``ap => a`` on ``a(100:104)`` makes ap(100) the same
        // element a(100) is.  A SECTION target does not come through here —
        // the lowering emits ``ptr_array_bind_section`` for it (whose result
        // is 1-based, F2018 9.7.1.1) — so this overload sees only whole
        // arrays, and pinning 1 read the first element as a(1) of a
        // non-1-based array (measured: gap_dg_char_result_4).
        lb_ = target.lbound(0);
        for (int k = 0; k < N && k < 7; ++k) lbs_[k] = target.lbound(k);
        // The pointer's bounds are the TARGET's, rank included — a rank-2
        // target is a rank-2 pointer.
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        for (int k = 0; k < N && k < 7; ++k) _e[k] = target.extent(k);
        set_shape(N, _e);
    }

    // Any other array-shaped target that carries its own extent — the
    // compiler-descriptor mirror an assumed-shape dummy restores
    // (``f2c::array<T, N, f2c::abi>`` = ``fortran_array``) is a class, so it
    // is neither a bare ``T`` nor an ``f2c::arr``.  It spells its element
    // pointer ``base()`` (its ``data`` member is the descriptor field) and
    // its extent ``extent(k)``; constrained on exactly those, so it cannot
    // capture a scalar.  Kept apart from the ``data()`` overload because
    // this header is included before the descriptor's.
    template <typename Arr,
              typename = decltype(std::declval<Arr&>().base()),
              typename = decltype(std::declval<const Arr&>().extent(0))>
    void bind_to(Arr& target) {
        data_ = target.base();
        size_ = static_cast<std::size_t>(target.extent(0));
        assoc_ = true;
        owns_ = false;
        stride_ = 1;
        // A descriptor-shaped target states its own rank (``_f2c_rank``, the
        // constant every array representation carries); without it the
        // binding recorded only the flat element count.
        using _At = std::decay_t<Arr>;
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        const int _r = _rank_of<_At>();
        for (int k = 0; k < _r && k < 7; ++k) {
            _e[k] = target.extent(k);
            lbs_[k] = target.lbound(k);
        }
        if (_r > 0) lb_ = lbs_[0];
        set_shape(_r, _e);
    }

    // Any STATIC-SHAPE container the runtime also spells ``f2c::array<T>``
    // (``farrs`` — the flat module-array form) exposes its storage through
    // ``data()``/``capacity()``/``extent(k)`` and its rank as ``_f2c_rank``,
    // like every other array representation.  Matched structurally, so no
    // layer has to name the type; ``arr`` and the descriptor mirror above
    // have their own overloads and are unchanged.
    template <typename Arr,
              typename = std::enable_if_t<
                  !std::is_same_v<std::decay_t<Arr>, ptr_array<T>> && !std::is_same_v<std::decay_t<Arr>, T>>,
              typename = decltype(std::declval<const Arr&>().data()),
              typename = decltype(std::declval<const Arr&>().capacity()),
              typename = decltype(std::declval<const Arr&>().extent(0)),
              typename = std::enable_if_t<(std::decay_t<Arr>::_f2c_rank > 0)>>
    void bind_to(Arr& target) {
        data_ = const_cast<T*>(target.data());
        size_ = static_cast<std::size_t>(target.capacity());
        owns_ = false;
        stride_ = 1;
        lb_ = 1;
        int _e[7] = {0, 0, 0, 0, 0, 0, 0};
        constexpr int _r = std::decay_t<Arr>::_f2c_rank;
        for (int k = 0; k < _r && k < 7; ++k) {
            _e[k] = target.extent(k);
            lbs_[k] = 1;
        }
        set_shape(_r, _e);
    }

    // A WHOLE-ARRAY PART REFERENCE (``vtab%rvar => x%r`` over an array of
    // derived type) designates an array of the component, so a pointer binds
    // to it exactly as to any other array value (F2018 9.7.2 makes the
    // reference an array).  Its elements sit at a CONSTANT offset inside the
    // base's elements, so the association is a strided view of the base's
    // storage: the first element's address plus the distance between two
    // consecutive ones.  Declared here (where the binding lives), DEFINED in
    // part_ref.h (where the view is complete) — the same arrangement
    // ``to_arr`` uses.  Enabled only for a component of this element type, so
    // it cannot capture a projection of some other type.
    template <typename Base, typename Acc,
              typename = std::enable_if_t<std::is_same_v<std::decay_t<
                  decltype(std::declval<const part_ref_view<Base, Acc>&>()
                               .flat_elem(0))>, T>>>
    void bind_to(const part_ref_view<Base, Acc>& target);

    // Fortran array pointer to another POINTER ARRAY: ``q => p``.  A pointer
    // array denotes its TARGET, so the binding takes the target's buffer and
    // length — the same rule as the ``arr`` overload above, whose
    // ``data()``/``capacity()`` a ``ptr_array`` also has (it is the rank-1
    // array API every intrinsic in this runtime is written against).  Without
    // it ``q => p`` on two pointer arrays had no candidate at all (measured:
    // gap_dg_associated_target_2).
    void bind_to(const ptr_array<T>& target) {
        // A pointer binding takes the TARGET, and ``target`` may be a
        // temporary (a section's materialization): its ``data()`` is the
        // const overload, while the binding designates the same mutable
        // storage the temporary aliases — the same const_cast the section
        // accessor above performs.
        data_ = const_cast<T*>(target.data());
        size_ = target.size();
        assoc_ = target.assoc_;
        owns_ = false;
        stride_ = target.stride_;
        // F2018 9.7.1.2: the pointer's bounds ARE the target's — a target
        // allocated ``t(-1:5)`` gives ``p`` the lower bound -1, so ``p(1)``
        // designates the same element ``t(1)`` does.  Copying only the
        // buffer left ``lb_`` at its previous value and the association
        // read the WRONG element (gap_dg_PR85868A's ``u => t``).
        lb_ = target.lb_;
        for (int k = 0; k < 7; ++k) lbs_[k] = target.lbs_[k];
        set_shape(target.ndim_, target.ext_);
    }

    // ── IS_CONTIGUOUS of a SECTION of this pointer ──
    //
    // F2018 16.9.96 asks whether the array's elements are contiguous, and for
    // a SECTION the answer is its STRIDE — nothing else.  The section
    // designator itself (``p(::s)``) has no C++ object here, because
    // ``operator()`` materializes a rank-1 section into an owning ``arr``
    // (F2018 15.5.5.2's copy-in), and a materialized copy is dense by
    // construction — so the fact being asked about is gone before the
    // inquiry could read it.  The rank-N form keeps a lazy handle
    // (``arrs_section``) that states it; this is the rank-1 answer, computed
    // from the two strides the inquiry is about:
    //
    //   * the SECTION's step ``st`` (``p(::2)`` → 2), and
    //   * the association's own element stride (``p => a(1:9:2)`` → 2).
    //
    // Both must be 1 for the elements to be adjacent.  The BOUNDS do not
    // enter: a zero-sized section answers by stride alone, which is what
    // every compiler here does (measured against gfortran in
    // tests/e2e_single/gap_dg_is_contiguous_1.f90 — ``a(2:1:s)`` is false
    // for s=4 and true for s=1).
    bool section_contiguous(int st) const { return st == 1 && contiguous(); }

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
            assoc_ = true;
            owns_ = false;
            stride_ = 1;
        }
    }

    // Alternative: bind to raw [first, last) — non-owning view (already exists as assign)
    void bind_to(T* first, T* last) { assign(first, last); }

    // Fortran NULLIFY: p => NULL()  →  p.nullify()
    void nullify() {
        data_ = nullptr;
        size_ = 0;
        assoc_ = false;
        owns_ = false;
        stride_ = 1;
    }

    // Fortran array slice view: p(2:4) → p.slice({2, 4}) returns slice_view.
    // Compatible with write_builder generic template (has size() and flat_elem).
    struct slice_view {
        T* _start;
        int _count;
        slice_view(T* start, int count) : _start(start), _count(count) {}
        int size() const { return _count; }
        T& flat_elem(int i) { return _start[i]; }
        const T& flat_elem(int i) const { return _start[i]; }
        T* data() { return _start; }
        const T* data() const { return _start; }
        slice_view& operator=(T val) {
            for (int i = 0; i < _count; i++) _start[i] = val;
            return *this;
        }
        slice_view& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            std::copy(il.begin(), il.begin() + n, _start);
            return *this;
        }
    };

    // 1D slice: p.slice({2, 4}) → elements 2..4 of the pointer array
    slice_view slice(std::initializer_list<int> range) {
        if (range.size() >= 2) {
            auto it = range.begin();
            int lo = *it++;
            int hi = *it;
            return {data_ + (lo - 1), hi - lo + 1};
        }
        return {nullptr, 0};
    }

    // Shrink-to-fit no-op (compatibility with codegen fallback)
    void shrink_to_fit() {}

    // ── array_intrinsics_v2.h compatibility ──────────────────────
    // A POINTER array is rank-1 in this runtime, so the dimensional
    // accessors the intrinsics share with f2c::arr report a single
    // dimension.  They exist so the array intrinsics (sum/maxval/size/…)
    // can be written once against the rank-1 API instead of needing a
    // near-duplicate overload per intrinsic (round-26 audit O2: SUM on a
    // pointer array had no matching overload at all).
    std::size_t capacity() const { return size_; }
    int extent(int d) const {
        if (ndim_ > 0) return (d >= 0 && d < ndim_) ? ext_[d] : 0;
        return d == 0 ? static_cast<int>(size_) : 0;
    }
    // The rank this association has, when it was recorded (0 = flat).
    int rank() const { return ndim_; }
    // Record the shape an association gives the pointer.  F2018 9.7.1.2: a
    // pointer's bounds ARE its target's bounds, so a rank-N target states N
    // extents and the container stops answering "rank 1".
    void set_shape(int ndim, const int* ext) {
        ndim_ = (ndim > 0 && ndim <= 7) ? ndim : 0;
        for (int k = 0; k < ndim_; ++k) ext_[k] = ext[k];
    }
    int dims() const { return 1; }
    int shape_at(int i) const { return i == 0 ? static_cast<int>(size_) : 0; }

};

// ── A pointer array ASSOCIATED WITH A SECTION OF ANOTHER POINTER ─
// ``tp => tt(4:ubound(tt,1):3)`` — the target is a section whose own
// designator is a POINTER array.  Defined in array_v2.h, beside the section
// count rule and the sibling binders.
//
// Why this is NOT the section accessor: ``tt({lo, hi, st})`` is the section
// as a VALUE, which F2018 15.5.5.2 associates through a temporary — so it
// MATERIALIZES, and a materialized value is exactly what a pointer may not
// designate (the association would outlive it).  The statement being
// translated here is the pointer assignment (9.7.1 R927), whose object is
// the SECTION as a designator: the association starts at the section's first
// element and walks with the SECTION's step composed with the pointer's own,
// which is what the reference compiler records (``is_contiguous(tp)`` is
// FALSE for a step of 3).  Routing the designator through the value
// accessor therefore both gathered (a copy) and lost the step, and the
// gather is what the "materialized array value" guard refused.
template<typename T>
void ptr_array_bind_ptr_section(ptr_array<T>& p, const ptr_array<T>& t,
                                int lo, int hi, int st);

// ── A pointer array ASSOCIATED WITH an array value ──────────────
//
// A ``pointer`` dummy (``integer, pointer, intent(in) :: a(:)``) crosses the
// ABI as the ``ptr_array`` OBJECT, and its bounds are its target's
// (F2018 9.7.1.2).  A caller whose actual is not a pointer ARRAY — a whole
// array, or a section of one (``call p(t(:), e)``) — therefore has no object
// to pass: the section denotes elements, not a pointer.  Fortran associates
// the dummy with that array through a descriptor of its own, whose lower
// bound is the DUMMY's (1 for the ``(:)`` spelling), which is exactly the
// value this builds.
//
// The result is passed through ``f2c_arg``, whose address-of-a-temporary form
// keeps it alive for the full call expression — the same lifetime the
// runtime already relies on for a literal actual.
template<typename T, typename A>
inline ptr_array<T> ptr_array_view(const A& a) {
    ptr_array<T> r;
    r.data_ = const_cast<T*>(static_cast<const T*>(a.data()));
    r.size_ = static_cast<std::size_t>(a.size());
    r.owns_ = false;
    r.stride_ = 1;
    return r;
}

} // namespace f2c
