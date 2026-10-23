// ═══════════════════════════════════════════════════════════════
// alforce runtime — native-Fortran CLASS descriptor + dynamic type tag
//
//   Fortran:  class(t), intent(inout) :: self      (finite polymorphic)
//   C++      : f2c::class_desc<t>* self   (crossed by ADDRESS)
//
//   Fortran:  class(*), intent(inout) :: x         (unlimited polymorphic)
//   C++      : f2c::poly* x               (crossed by ADDRESS)
//
// ── The finite-polymorphic descriptor (class(t)) ───────────────
//
// A dummy declared ``class(t)`` is POLYMORPHIC, and every supported
// native compiler passes such a dummy as a two-word descriptor rather than
// as the object's address:
//
//     struct { T* data; void* type_info; }
//
// The callee reaches the object through the FIRST word.  A caller that
// instead hands over the data pointer itself is faithfully sending the
// object's address where the callee reads a descriptor — the callee then
// treats the object's first bytes as the descriptor's ``data`` field and
// dereferences them (measured: gfortran SIGSEGVs, ifort's
// ``class(t)::self`` body stores through the garbage pointer).
//
// The layout is not a guess and not compiler-specific in its first two
// words: disassembling a native caller of ``class(t)::self`` on this
// machine shows both gfortran and ifort building ``{ .data = &obj,
// .type_info = <vtbl/dyntype> }`` and invoking the callee with the
// descriptor's ADDRESS, and both callees read ``data`` from offset 0 and
// ``type_info`` from offset 8 — the same two words in the same order.
//
// ── The unlimited-polymorphic descriptor (class(*)) ────────────
//
// ``class(*)`` has NO declared type: the object's type is its DYNAMIC type,
// so a descriptor that carries only the object address cannot answer a
// SELECT TYPE guard.  The one Fortran compiler available on this machine
// (gfortran 15) defines for an unlimited polymorphic entity a THREE-word
// descriptor, which is the layout implemented here:
//
//     struct { void* data; <vtype>* _vptr; size_t _len; }
//
// measured with ``gfortran -fdump-tree-original`` on
// ``class(*), allocatable :: a ... call sub(a)`` with
// ``sub(class(*), intent(in))``:
//
//     static struct __class__STAR_a a = {._vptr=..., ._len=0};
//     a._data = __builtin_malloc(3); a._len = 3;
//     a._vptr = &__vtab_CHARACTER_1_;  sub (&x.2);
//
// ``_len`` is the CHARACTER length of the dynamic value; word 1 is the
// compiler's own vtype pointer (``type_info``).
//
// That second word is the NATIVE compiler's type_info slot, and this
// runtime puts an F2C tag token in it.  The two are told apart by the tag's
// own first word: an f2c token is a ``poly_type`` whose ``magic`` is
// ``POLY_TAG_MAGIC`` and which is CONSTANT-INITIALISED, so no global
// initialisation order is involved.  A NULL slot means "no dynamic type"
// (an unallocated/unassociated polymorphic entity, F2018 11.1.3.3: no
// ``type is`` guard matches, and the CLASS DEFAULT branch runs).  A
// NON-NULL slot that is not an f2c token is a native compiler's vtype: the
// checked matchers (``poly_type_is`` / ``poly_class_is``) ABORT instead of
// answering, because comparing it as if it were a token would silently
// translate the wrong branch.  Both sides of every call this build emits
// for a converted procedure are f2c-generated, so the token is always ours
// there; the mixed case is the one the abort protects.
//
// The tag tokens themselves are per-type statics produced by
// ``poly_tag_scalar<T, CATEGORY, KIND>()`` / ``poly_tag_derived<T>()``.
// Both the producer (the site that knows the value's dynamic type) and the
// consumer (the SELECT TYPE guard) spell the same token for the same type,
// so matching is pointer identity and needs no registration.
//
// ``class_desc`` remains the FINITE polymorphic (``class(t)``) descriptor
// and is still what crosses to a NATIVE module procedure.  ``type_info``
// there is left null for the same reason as before: a native callee is
// handed the object it declared, and the shapes alforce lowers never make a
// native side observe the dynamic type of a ``class(t)`` dummy.
//
// This is the SCALAR analogue of ``f2c::fortran_array``: a descriptor view
// whose whole value is what the native side defines, so it crosses the ABI
// by address (``is_abi_descriptor``).
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <new>

namespace f2c {

struct poly_type;   // the dynamic-type token, defined below

// ═══════════════════════════════════════════════════════════════
// Dynamic type tags (unlimited polymorphic)
// ═══════════════════════════════════════════════════════════════

// The Fortran type categories a tag can name.  ``poly_invalid`` is never
// produced; it is the "no tag" answer the matchers give for a null slot.
enum poly_category_t {
    poly_invalid   = 0,
    poly_integer   = 1,
    poly_real      = 2,
    poly_complex   = 3,
    poly_logical   = 4,
    poly_character = 5,
    poly_derived   = 6,
};

// The discriminator in the tag's first word: "f2c_poly" in ASCII.  A native
// compiler's vtype starts with its own ``_hash`` (32-bit), which cannot
// equal this 64-bit constant.
inline constexpr uint64_t POLY_TAG_MAGIC = 0x6632635F706F6C79ULL;

//: "the length comes from the value" — the default of the builders below.
inline constexpr size_t POLY_LEN_FROM_VALUE = static_cast<size_t>(-1);

// One operation a dynamic type implements: the binding NAME a reference
// wrote (``o%name(...)``) and the address that type implements it at.  A
// ``DEFERRED`` binding names no procedure at all (F2018 R446), so which
// address a reference reaches is decided by the OBJECT's dynamic type — the
// same rule that decides every other use of a polymorphic entity
// (F2018 15.5.2.4).  The address is a plain ``void*``: every converted
// procedure crosses the Fortran ABI as the all-``void*`` form, so the call
// site casts it to the interface it already knows.
struct poly_binding {
    const char* name;
    void* addr;
};

// The STORAGE element of a polymorphic array.  A CHARACTER element is a raw
// ``char``: the array's storage is the FLAT CHARACTER BUFFER a native
// descriptor points at, with the element length beside it — the layout
// ``fstrs_view`` reads and the one gfortran builds (``_data`` points at the
// characters, ``_len`` holds the length).  A ``fstring`` object stored per
// element would put C++ object bytes where the characters belong.
template<typename T> struct poly_elem { using type = T; };
template<size_t N> struct poly_elem<fstring<N>> { using type = char; };
// A scalar ALLOCATABLE/POINTER source (``f2c::scalar_ptr<T>``) holds its
// value in the POINTEE: the descriptor is not the value, and its storage is
// one pointer, not the characters.  ``character(len=3), allocatable :: s``
// is exactly this shape, so without the delegation the polymorphic
// destination stored a pointer's BYTES and reported length 0 (measured:
// gap_dg_move_alloc_19's ``call move_alloc(dummy2, poly)``).
template<typename T> struct poly_elem<scalar_ptr<T>> : poly_elem<T> {};
// The deferred-length ALLOCATABLE CHARACTER descriptor stores CHARACTERS,
// exactly as ``fstring_dyn`` does (its data() is the flat buffer).
template<> struct poly_elem<fortran_char> { using type = char; };
template<> struct poly_elem<fstring_view> { using type = char; };
template<> struct poly_elem<fstring_dyn> { using type = char; };
template<> struct poly_elem<char> { using type = char; };
template<> struct poly_elem<const char*> { using type = char; };
template<> struct poly_elem<char*> { using type = char; };
template<size_t N> struct poly_elem<char[N]> { using type = char; };
template<size_t N> struct poly_elem<const char[N]> { using type = char; };

// The CHARACTER data of a source value, whatever spelling it has, and its
// length.  Both come from the VALUE (its LEN type parameter or its literal
// length), never from a call site.
inline size_t poly_value_len(char) { return 1; }
inline size_t poly_value_len(const char* s) { return s ? std::strlen(s) : 0; }
template<size_t N>
inline size_t poly_value_len(const char (&)[N]) { return N - 1; }
inline size_t poly_value_len(const fstring_view& s) { return s.len(); }
inline size_t poly_value_len(const fstring_dyn& s) { return s.len(); }
// The ALLOCATABLE deferred-length CHARACTER descriptor (``character(len=:),
// allocatable``): its stored length is the value's, exactly like
// ``fstring_dyn``'s.  Without this overload the generic 0 applied and a
// MOVE_ALLOC into a ``class(*)`` produced a zero-length value.
inline size_t poly_value_len(const fortran_char& s) { return s.len(); }
template<size_t N>
inline size_t poly_value_len(const fstring<N>&) { return N; }
// The FALLBACK — a value with no CHARACTER length of its own — declared
// BEFORE the descriptor overload below, because that overload's body calls
// ``poly_value_len(*s.data())`` with a DEPENDENT argument: the unqualified
// lookup for it happens at this definition point (ADL cannot help — the
// pointee is a user type in the global namespace while these overloads live
// in ``f2c``), so a fallback declared after this line is invisible and a
// derived-type pointee matched nothing ("no matching function for call to
// poly_value_len(const t&)").  Overload resolution still prefers every
// more specific overload above, wherever it is declared.
template<typename T>
inline size_t poly_value_len(const T&) { return 0; }
// The descriptor's value is its POINTEE's (see ``poly_elem`` above): a
// disassociated descriptor has no value at all.
template<typename T>
inline size_t poly_value_len(const scalar_ptr<T>& s) {
    return s.data() ? poly_value_len(*s.data()) : 0;
}

inline const char* poly_char_ptr(const char* s) { return s ? s : ""; }
template<size_t N>
inline const char* poly_char_ptr(const char (&s)[N]) { return s; }
template<size_t N>
inline const char* poly_char_ptr(const fstring<N>& s) { return s.data(); }
inline const char* poly_char_ptr(const fstring_dyn& s) { return s.data(); }
inline const char* poly_char_ptr(const fstring_view& s) { return s.data(); }
inline const char* poly_char_ptr(const fortran_char& s) { return s.data(); }
template<typename T>
inline const char* poly_char_ptr(const scalar_ptr<T>& s) {
    return s.data() ? poly_char_ptr(*s.data()) : "";
}

inline fstring_dyn poly_to_dyn(const char* s) {
    fstring_dyn d(std::strlen(s));
    d.assign(s, std::strlen(s));
    return d;
}
template<size_t N>
inline fstring_dyn poly_to_dyn(const char (&s)[N]) {
    return poly_to_dyn(static_cast<const char*>(s));
}
template<size_t N>
inline fstring_dyn poly_to_dyn(const fstring<N>& s) {
    fstring_dyn d(N);
    d.assign(s.data(), N);
    return d;
}
inline fstring_dyn poly_to_dyn(const fstring_dyn& s) {
    fstring_dyn d(s.len());
    d.assign(s.data(), s.len());
    return d;
}
inline fstring_dyn poly_to_dyn(const fstring_view& s) {
    fstring_dyn d(s.len());
    d.assign(s.data(), s.len());
    return d;
}
inline fstring_dyn poly_to_dyn(const fortran_char& s) {
    return poly_to_dyn(fstring_view(s.data(), s.len()));
}

// One tag object per dynamic type.  ``extends`` chains a derived type to its
// EXTENDS parent (null at a root); the CHARACTER length is NOT part of the
// type — it is a value's own type parameter and lives in the descriptor.
struct poly_type {
    uint64_t magic;
    int category;
    int kind;                 // Fortran KIND (byte width, except COMPLEX)
    size_t size;              // sizeof one STORAGE element (1 for CHARACTER)
    const poly_type* extends; // derived only: EXTENDS parent token
    const char* name;         // derived only: type name for diagnostics
    // ``destroy``/``clone`` take the STORAGE UNIT COUNT: a CHARACTER value's
    // storage is a flat buffer of ``len`` characters, everything else one
    // element.
    void (*destroy)(void*, size_t);
    void* (*clone)(const void*, size_t);
    // The array forms take a BYTE count.
    void (*destroy_array)(void*);
    void* (*clone_array)(const void*, size_t);
    void* (*alloc_array)(size_t);
    // A DEFAULT-CONSTRUCTED storage element — what ``ALLOCATE(t :: x)``
    // needs, where the type is the type-spec's and the caller only has its
    // token.  ``clone`` cannot answer it (it copies an existing value) and
    // the byte count alone cannot construct one.
    void* (*create)();
    // The type's OWN operations, for a call the dynamic type decides
    // (a ``DEFERRED`` type-bound binding, F2018 R446 with 15.5.2.4).  Each
    // entry states a name the type implements and the address it implements
    // it at; the entry is emitted BESIDE THE STRUCT DECLARATION, because the
    // declaration is the only authority on what a type's bindings are.
    // ``nullptr``/0 on a type with none, which is every intrinsic type and
    // every derived type that overrides nothing.
    const poly_binding* bindings;
    size_t n_bindings;
};

// A value's storage: the element type is the TAG's declared one, so an
// INTEGER(1) element (``signed char``) is never confused with a CHARACTER
// one (``char``).
template<typename T>
inline void poly_destroy_scalar(void* p, size_t n) {
    using E = typename poly_elem<T>::type;
    if constexpr (std::is_same_v<E, char>) {
        (void)n;
        delete[] static_cast<char*>(p);
    } else {
        (void)n;
        delete static_cast<E*>(p);
    }
}

template<typename T>
inline void* poly_clone_scalar(const void* p, size_t n) {
    using E = typename poly_elem<T>::type;
    if constexpr (std::is_same_v<E, char>) {
        char* d = new char[n > 0 ? n : 1]();
        if (n > 0) std::memcpy(d, p, n);
        return d;
    } else {
        (void)n;
        return new E(*static_cast<const E*>(p));
    }
}

template<typename T>
inline void poly_destroy_array(void* p) {
    delete[] static_cast<typename poly_elem<T>::type*>(p);
}

template<typename T>
inline void* poly_clone_array(const void* p, size_t bytes) {
    using E = typename poly_elem<T>::type;
    E* d = new E[bytes > 0 ? bytes : 1]();
    std::memcpy(d, p, bytes * sizeof(E));
    return d;
}

template<typename T>
inline void* poly_alloc_array(size_t bytes) {
    using E = typename poly_elem<T>::type;
    return new E[bytes > 0 ? bytes : 1]();
}

// A DEFAULT-CONSTRUCTED element of the tag's type: the storage ALLOCATE's
// type-spec asks for, built by the type that knows its own constructor.
template<typename T>
inline void* poly_create_scalar() {
    using E = typename poly_elem<T>::type;
    if constexpr (std::is_same_v<E, char>) {
        return new char[1]();
    } else {
        return new E();
    }
}

// A NATIVE compiler's type_info in the descriptor's second word.  See the
// header comment: null is "no dynamic type", ours is a valid token, anything
// else is foreign and must not be interpreted.
inline bool poly_tag_is_ours(const void* tag) {
    if (tag == nullptr) return false;
    return static_cast<const poly_type*>(tag)->magic == POLY_TAG_MAGIC;
}

// Whether the descriptor holds an f2c tag.  A foreign (native) tag is not
// silently treated as absent: a dynamic type check on it would otherwise
// dispatch the wrong branch, which is a wrong program rather than a loud
// failure.
inline bool poly_tag_matches(const void* tag) {
    if (tag == nullptr) return false;
    if (!poly_tag_is_ours(tag)) {
        std::fprintf(stderr,
                     "alforce runtime: a CLASS(*) type tag is not an alforce "
                     "token (native compiler type_info in the descriptor); "
                     "a SELECT TYPE over a native polymorphic actual is not "
                     "supported\n");
        std::abort();
    }
    return true;
}

// The tag of an INTRINSIC type, identified by its Fortran category and KIND
// rather than by its C++ spelling: ``integer(1)`` and ``logical(1)`` are the
// same C++ type (int8_t), so a purely type-derived token would conflate
// them.  The template parameters make the static one per (T, category, kind),
// so the token is constant-initialised and needs no registration.
template<typename T, int CATEGORY, int KIND>
inline const poly_type* poly_tag_scalar() {
    static const poly_type tag = {
        POLY_TAG_MAGIC, CATEGORY, KIND, sizeof(typename poly_elem<T>::type),
        nullptr, nullptr,
        &poly_destroy_scalar<T>, &poly_clone_scalar<T>,
        &poly_destroy_array<T>, &poly_clone_array<T>, &poly_alloc_array<T>,
        &poly_create_scalar<T>,
        nullptr, 0,
    };
    return &tag;
}

// EXTENDS parent of a derived type.  ``void`` at a root.  The emitter
// specialises this beside each generated struct, so the chain is a property
// of the type declaration (the authority) and not of any call site.
template<typename T>
struct poly_parent { using type = void; };

// The operations a derived type implements, for the calls its dynamic type
// decides.  Defaulted empty and specialised by the emitter BESIDE THE
// STRUCT DECLARATION — the same arrangement, and for the same reason, as
// ``poly_parent``: which bindings a type has is a fact about its
// declaration, and no call site may guess it.
template<typename T>
struct poly_bindings {
    static const poly_binding* table(size_t& n) { n = 0; return nullptr; }
};

template<typename T>
inline const poly_type* poly_tag_derived();

template<typename T>
inline const poly_type* poly_tag_derived_parent() {
    using P = typename poly_parent<T>::type;
    if constexpr (std::is_void<P>::value) {
        return nullptr;
    } else {
        return poly_tag_derived<P>();
    }
}

// One token per derived type.  ``extends`` is part of the DECLARATION's
// trait, so every site that tags a value of this type gets the same chain.
template<typename T>
inline const poly_type* poly_tag_derived() {
    size_t nb = 0;
    const poly_binding* bt = poly_bindings<T>::table(nb);
    static const poly_type tag = {
        POLY_TAG_MAGIC, poly_derived, 0, sizeof(T),
        poly_tag_derived_parent<T>(), nullptr,
        &poly_destroy_scalar<T>, &poly_clone_scalar<T>,
        &poly_destroy_array<T>, &poly_clone_array<T>, &poly_alloc_array<T>,
        &poly_create_scalar<T>,
        bt, nb,
    };
    return &tag;
}

// The DECLARED type of a polymorphic entity (``class(t)``): its own token,
// which is what ALLOCATE without a type-spec makes the dynamic type.
// Defined after ``poly_tag_derived`` (its definition), declared here for the
// descriptor below.
template<typename T>
inline const poly_type* tag_of();

// ── The finite-polymorphic entity (``class(t)``) ───────────────
//
// A ``class(t)`` VARIABLE, COMPONENT and DUMMY all hold the same
// two-word descriptor a compiler builds for them:
//
//     struct { T* data; const poly_type* type_info; }
//
// which is what the ABI section above describes for a NATIVE callee — the
// same two words, in the same order, for the same reason.  Word 0 is the
// object; word 1 is its DYNAMIC type.
//
// Word 1 is where this runtime departs from the native compiler, and it
// departs the same way the ``class(*)`` descriptor below does: the slot
// holds an f2c tag token instead of the compiler's vtype, told apart by the
// token's own ``magic``.  A native caller never produces one (its word 1 is
// a vtype, which no f2c matcher interprets), and a native callee is handed
// the null ``make_class_desc`` builds — the shapes this build converts never
// make a native side observe the dynamic type of a ``class(t)`` dummy.
//
// A NULL word 1 means "the dynamic type is not known" (an entity that was
// never associated, or one whose tag no producer established).  F2018
// 11.1.3.3 then selects no ``TYPE IS``/``CLASS IS`` guard and runs the
// ``CLASS DEFAULT`` branch — the same answer the declaration alone can give.
//
// The container is deliberately NOT ``scalar_ptr<T>`` with a field added:
// a ``class(t)`` component sits in a derived type whose layout a native
// module also defines, and gfortran's layout for exactly this declaration is
// these two words (measured with DWARF: ``class(base), pointer :: p`` inside
// a type is 16 bytes, ``{data, vptr}``).  A third word would move every
// following component.
template<typename T>
struct class_desc {
    T* data = nullptr;               // the object this descriptor designates
    const poly_type* type_info = nullptr;   // its dynamic type (see above)

    class_desc() = default;
    class_desc(std::nullptr_t) {}
    class_desc(null_ptr_t) {}
    // A bare object address states no dynamic type; the tagged builder below
    // is what a site that knows the type uses.
    class_desc(T* p) : data(p) {}
    class_desc(T* p, const poly_type* tag) : data(p), type_info(tag) {}

    // ── Association (``p => target``, F2018 10.2.2) ──
    // ``p => target`` where the target is a CONCRETE object: the target's
    // declared type IS the association's dynamic type, and the lowering —
    // the layer that knows that type — states it.  A descriptor-to-descriptor
    // association carries the source's own tag, because a polymorphic
    // target's dynamic type is a run-time fact.
    void bind_ptr(T* p, const poly_type* tag) { data = p; type_info = tag; }
    // The same association where the target's declared type EXTENDS this
    // descriptor's (F2018 10.2.2): the descriptor designates the target's
    // PARENT part.  ``EXTENDS`` is a named base subobject in this runtime,
    // so the conversion is the struct's own converting operator — a
    // ``static_cast`` between the two unrelated struct types is not a cast
    // C++ has.  Constrained on that recorded parent (``poly_parent``), so an
    // unrelated pointer stays a build failure (measured:
    // gap_dg_class_63's ``ptr => this%container%vec_elem``, a
    // ``class(gfc_cont_elem_t)`` pointer over ``vector_elem_t``).
    template<typename U, std::enable_if_t<
        !std::is_same_v<U, T>
        && (std::is_base_of_v<T, U>
            || std::is_same_v<typename poly_parent<U>::type, T>), int> = 0>
    void bind_ptr(U* p, const poly_type* tag) {
        data = p ? &static_cast<T&>(*p) : nullptr;
        type_info = tag;
    }
    void bind_ptr(const class_desc& other) {
        data = other.data;
        type_info = other.type_info;
    }

    // ``p => target`` where the target is a SCALAR POINTER/ALLOCATABLE
    // descriptor (``f2c::scalar_ptr<U>``).  F2018 10.2.2 associates the
    // pointer with the target's TARGET, so the association designates the
    // POINTEE the descriptor designates — never the descriptor object
    // itself.  The dynamic type is U, the pointee's DECLARED type: the
    // lowering that knows it states the tag, exactly as for a concrete
    // target.  ``bind_ptr(other)`` above would compile for a
    // ``class_desc<scalar_ptr<U>>`` receiver only, so this template is what
    // makes ``pointer component => pointer variable`` (gap_dg_pr88688's
    // ``my%ptr => ip``) expressible at all.
    //
    // Gated on U being an ancestor-or-same as T: the descriptor's data field
    // is ``T*``, so an unrelated U is not an association Fortran allows
    // (F2018 10.2.2's declared-type rule) and must stay a build failure.
    //
    // "Ancestor" is the DECLARATION's relation, and an ``EXTENDS`` parent is
    // a NAMED BASE SUBOBJECT in this runtime rather than C++ inheritance —
    // the emitter records the chain in ``poly_parent`` and gives the struct
    // a converting operator to that subobject.  So the constraint reads
    // ``is_base_of`` OR that recorded parent (a plain ``is_base_of`` rejected
    // every genuine extension: gap_dg_class_63's ``ptr => this%container%vec_elem``
    // on ``class(gfc_cont_elem_t)`` over ``vector_elem_t``), and the address
    // is taken through the same conversion the ``operator=(U*)`` above uses —
    // ``static_cast<T*>(U*)`` is not a cast C++ has between two unrelated
    // struct types.
    template<typename U, std::enable_if_t<
        std::is_same_v<U, T> || std::is_base_of_v<T, U>
        || std::is_same_v<typename poly_parent<U>::type, T>, int> = 0>
    void bind_ptr(const f2c::scalar_ptr<U>& p, const poly_type* tag) {
        // The SAME conversion ``operator=(U*)`` uses — the pointee IS the
        // target object, and an ``EXTENDS`` child reaches its parent
        // through the struct's own converting operator.
        U* _u = const_cast<U*>(p.data());
        data = _u ? &static_cast<T&>(*_u) : nullptr;
        type_info = tag;
    }

    class_desc& operator=(T* p) { data = p; type_info = nullptr; return *this; }
    class_desc& operator=(std::nullptr_t) {
        data = nullptr; type_info = nullptr; return *this;
    }
    class_desc& operator=(null_ptr_t) {
        data = nullptr; type_info = nullptr; return *this;
    }

    // ``b = a`` — intrinsic assignment between two polymorphic entities:
    // the VALUE is copied and the target takes the source's dynamic type.
    class_desc& operator=(const class_desc& rhs) {
        if (this != &rhs) assign_from(rhs);
        return *this;
    }

    // ``x = value`` — intrinsic assignment from a CONCRETE value.  A value
    // only ever has the type it was declared with, so its own type IS the
    // dynamic type the descriptor must now state; an unallocated descriptor
    // is allocated by the assignment (F2018 10.2.1.3), the same rule
    // ``scalar_ptr::operator=`` states.
    class_desc& operator=(const T& v) {
        assign_value(v, tag_of<T>());
        return *this;
    }

    // ``x = value`` where the value's type EXTENDS the declared one
    // (F2018 10.2.1.3): an intrinsic assignment gives the entity the VALUE's
    // dynamic type, so the storage must be the extension's — and the parts
    // the extension adds stay readable by a later ``type is (ext)`` branch.
    //
    // This overload exists because the base one above would otherwise WIN:
    // an extension in this runtime is CONTAINMENT with a converting
    // operator to its parent (7.5.1), so ``d = child_value`` matches
    // ``operator=(const T&)`` after one user-defined conversion — a better
    // sequence than any template — and the assignment then stored a BASE
    // copy.  Measured: gap_dg_finalize_14's ``p(2)%shape_v =
    // circle_type(...)`` dropped ``radius_`` and set the tag to the parent,
    // so the following ``draw`` dispatched to the parent's implementor.
    //
    // Constrained on the DECLARATION's parent chain (``poly_parent``), the
    // same trait ``bind_ptr`` reads, so an unrelated type is still not an
    // assignment Fortran allows.
    template<typename U, std::enable_if_t<
        !std::is_same_v<U, T>
        && (std::is_base_of_v<T, U>
            || std::is_same_v<typename poly_parent<U>::type, T>), int> = 0>
    class_desc& operator=(const U& v) {
        assign_value(v, poly_tag_derived<U>());
        return *this;
    }

    void assign_from(const class_desc& rhs) {
        if (rhs.data == nullptr) {
            deallocate();
            return;
        }
        if (data != nullptr && type_info != nullptr) {
            type_info->destroy(data, 1);
        } else {
            delete data;
        }
        data = nullptr;
        if (rhs.type_info != nullptr && rhs.type_info->clone != nullptr) {
            data = static_cast<T*>(rhs.type_info->clone(rhs.data, 1));
            type_info = rhs.type_info;
        } else {
            // No tag on the source: the value's DECLARED type is the only
            // type this descriptor knows, and a copy of exactly that type is
            // the declared-type answer.
            data = new T(*rhs.data);
            type_info = nullptr;
        }
    }

    // An UNALLOCATED target takes the value AND its dynamic type; an
    // allocated one is REPLACED by the value, because the value's type is
    // what the descriptor must now state (F2018 10.2.1.3).
    //
    // The value's own C++ type U is the storage's type too: a ``type(ext)``
    // source stored into a ``class(base)`` entity keeps its ``ext`` parts,
    // which is what makes a later ``type is (ext)`` branch able to read them.
    // An extension is emitted as CONTAINMENT whose first member is the
    // parent, so its storage begins where the parent's does — the address is
    // the same object either way.
    template<typename U>
    void assign_value(const U& v, const poly_type* tag) {
        static_assert(std::is_convertible_v<U&, T&>,
                      "only the descriptor's declared type or an extension of "
                      "it can be stored into it");
        U* fresh = new U(v);
        if (data != nullptr && type_info != nullptr) type_info->destroy(data, 1);
        else delete data;
        data = reinterpret_cast<T*>(fresh);
        if (tag != nullptr) type_info = tag;
    }

    // ── Value context ──
    operator T&() { return *data; }
    operator const T&() const { return *data; }
    T* operator->() { return data; }
    const T* operator->() const { return data; }

    T* ptr() { return data; }
    const T* ptr() const { return data; }

    // ── ALLOCATE / DEALLOCATE ──
    //
    // ALLOCATE(x) keeps the DECLARED type as the dynamic type (F2018
    // 9.7.1.2 p3 — the type is the declared one unless the type-spec or
    // MOLD/SOURCE states another).
    int resize() {
        T* fresh = new T();
        if (data != nullptr && type_info != nullptr) type_info->destroy(data, 1);
        else delete data;
        data = fresh;
        type_info = tag_of<T>();
        return 0;
    }

    // ALLOCATE(x) where the DECLARATION says ALLOCATABLE — see
    // ``scalar_ptr::resize_alloc``: a re-ALLOCATE of an object that already
    // holds storage IS an error condition (F2018 7.5.6.3), reported through
    // STAT= when the statement carries one; the object is left exactly as it
    // was.  The same container also represents a POINTER, so the statement's
    // own attribute decides which rule applies.
    int resize_alloc() {
        if (alloc_stat_has_stat && data != nullptr)
            return alloc_stat_already_allocated;
        return resize();
    }

    // ALLOCATE(p) where *p* is a POINTER — see
    // ``scalar_ptr::resize_ptr``: the previous target stays allocated, so
    // this allocates without releasing it.
    int resize_ptr() {
        data = new T();
        type_info = tag_of<T>();
        return 0;
    }

    // ALLOCATE(t :: x) — the type-spec IS the dynamic type (F2018 9.7.1.2
    // p4), and the allocated object may be LARGER than the declared type.
    // The storage therefore comes from the tag's own ``create`` (the same
    // table the ``class(*)`` descriptor allocates through), and the object
    // is reached as a ``T`` because every extension starts with its parent.
    int resize_as(const poly_type* tag) {
        if (tag == nullptr || tag->create == nullptr) return resize();
        T* fresh = static_cast<T*>(tag->create());
        if (data != nullptr && type_info != nullptr) type_info->destroy(data, 1);
        else delete data;
        data = fresh;
        type_info = tag;
        return 0;
    }

    // MOLD=: the target takes the operand's DYNAMIC type (F2018 9.7.1.2) and
    // none of its value — a polymorphic operand's dynamic type is a run-time
    // fact its own descriptor states, while a concrete one's is its declared
    // type (verified against gfortran: ``allocate(x, mold=e)`` with
    // ``type(ext) :: e`` selects ``type is (ext)``).
    void mould_from(const class_desc& src) {
        resize_as(src.type_info);
    }
    template<typename U>
    void mould_from(const U&, const poly_type* tag) {
        resize_as(tag);
    }

    int deallocate() {
        const bool was = (data != nullptr);
        if (data != nullptr && type_info != nullptr) type_info->destroy(data, 1);
        else delete data;
        data = nullptr;
        type_info = nullptr;
        return was ? 0 : 1;
    }

    void nullify() { data = nullptr; type_info = nullptr; }
};

// The DECLARED type of a polymorphic entity (``class(t)``), defined: its own
// token, which is what ALLOCATE without a type-spec makes the dynamic type.
template<typename T>
inline const poly_type* tag_of() {
    if constexpr (std::is_class_v<T>) {
        return poly_tag_derived<T>();
    } else {
        return nullptr;
    }
}

// Wrap an object the caller already owns as the argument of a ``class(t)``
// dummy.  A CONCRETE object's declared type is the dynamic type it carries
// (a value only ever has the type it was declared with), so the tag is the
// object's own; a polymorphic actual already holds its tag, which the second
// overload forwards.  The no-tag form is the NATIVE call's: a native callee
// is handed the object it declared and is never asked for the dynamic type
// through an alforce token.
template<typename T>
inline class_desc<T> make_class_desc(T& obj) {
    return class_desc<T>(&obj, nullptr);
}

// The same descriptor when the ADDRESS and the DYNAMIC TYPE come from two
// different objects.
//
// F2018 15.5.2.4: when the actual is an object whose type EXTENDS the
// dummy's, the dummy is associated with the WHOLE actual — its dynamic type
// is the actual's — while the address it designates is the parent part.  In
// this runtime that part is a NAMED BASE SUBOBJECT (the struct holds it under
// the parent's own name and offers a converting operator), so a caller that
// projects it explicitly — an INHERITED type-bound binding, whose passed
// object is reached through the parent component — would otherwise state the
// PARENT as the dynamic type, and the dispatch finds the parent's
// implementor instead of the child's.
//
// ``tag`` is the actual's own dynamic type; ``part`` is what the descriptor
// addresses.  Stated as one operation because the two must always travel
// together.
template<typename Part>
inline class_desc<std::decay_t<Part>> make_class_desc_parent(
        Part&& part, const poly_type* tag) {
    using P = std::decay_t<Part>;
    return class_desc<P>(const_cast<P*>(std::addressof(part)), tag);
}

// The TAGGED builders (a CONVERTED callee's ``f2c::class_desc<T>`` dummy,
// whose SELECT TYPE guard reads the tag).  One per SHAPE an actual can have,
// because the dynamic type is a property of the OBJECT and each shape keeps
// the object somewhere else:
//
//   * a concrete object — it IS the object, so its own declared type is the
//     dynamic type (a value only ever has the type it was declared with);
//   * a ``scalar_ptr<U>`` (``type(u), pointer/allocatable``) — the object is
//     the POINTEE, whose declared type ``U`` is the dynamic type;
//   * a ``class_desc<U>`` — already carries both, so it is forwarded.
// ``T&&`` (forwarding): an INTENT(IN) actual arrives as a const alias and a
// class dummy may also be bound to an EXPRESSION, whose temporary lives until
// the end of the full call expression — exactly the lifetime the descriptor's
// address is used for.
template<typename T, typename = std::enable_if_t<
             !is_abi_descriptor<std::decay_t<T>>::value>>
inline class_desc<std::decay_t<T>> make_class_desc_tagged(T&& obj) {
    using U = std::decay_t<T>;
    return class_desc<U>(const_cast<U*>(&obj), tag_of<U>());
}

template<typename U>
inline class_desc<U> make_class_desc_tagged(const scalar_ptr<U>& p) {
    return class_desc<U>(const_cast<U*>(p.data()), tag_of<U>());
}

// A ``class(t)`` ACTUAL is forwarded AS ITSELF: the dummy denotes the
// caller's object (F2018 15.5.2.4), so a copy would swallow every statement
// the callee executes on it (MOVE_ALLOC, an assignment).  Returning a
// reference is what makes ``f2c_arg`` hand over the ADDRESS of the caller's
// descriptor instead of a fresh temporary's.
template<typename U>
inline class_desc<U>& make_class_desc_tagged(class_desc<U>& src) {
    return src;
}

// A const or temporary descriptor has no caller object to denote, so the
// value is what crosses.
template<typename U>
inline class_desc<U> make_class_desc_tagged(const class_desc<U>& src) {
    return src;
}


// ``class_desc`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines for a polymorphic dummy, so it must cross the
// ABI by ADDRESS — ``f2c_arg`` hands over ``&desc``, never the ``data``
// field.
template <typename T>
struct is_abi_descriptor<class_desc<T>> : std::true_type {};

// ── The unlimited-polymorphic scalar descriptor ────────────────
//
// Layout-compatible with gfortran's ``class(*)`` descriptor (data, vptr,
// len); see the header comment.  It owns nothing implicitly: the same
// object is also the storage of an ALLOCATABLE or the association of a
// POINTER, and ``deallocate`` is the operation that releases data — the
// ``scalar_ptr`` lifetime convention this runtime already uses.
struct poly {
    void* data = nullptr;
    const poly_type* type = nullptr;
    size_t len = 0;          // CHARACTER length of the dynamic value
    bool owns = true;        // false for an association (``p => q``)

    poly() = default;
    // ``class(*), pointer :: p => NULL()`` — the DISASSOCIATED state, which
    // is a state of this descriptor (no value, no tag).  Spelled as a
    // constructor so a declaration's initializer keeps the one
    // ``null_ptr()`` form every pointer declaration uses.
    poly(null_ptr_t) {}
    poly(std::nullptr_t) {}

    // The number of storage units this value's ``destroy``/``clone`` take.
    size_t stretch() const {
        return (type && type->category == poly_character) ? len : 1;
    }

    void deallocate() {
        if (data != nullptr && type != nullptr && owns) {
            type->destroy(data, stretch());
        }
        data = nullptr;
        type = nullptr;
        len = 0;
    }

    // Pointer association (``p => target``): shares the target, deallocates
    // nothing.  The tag is the target's own type, which is what the
    // association's dynamic type is (F2018 10.2.2).
    void bind_ptr(void* target, const poly_type* tag, size_t n = 0) {
        data = target;
        type = tag;
        len = n;
        owns = false;
    }

    // ``p => q`` between two polymorphic objects: SHARE q's value (and its
    // tag), copy nothing (F2018 10.2.2).
    void bind_from(const poly& src) {
        data = src.data;
        type = src.type;
        len = src.len;
        owns = false;
    }

    // A non-owning view of one element of a polymorphic array.
    void bind_elem(void* target, const poly_type* tag, size_t n) {
        bind_ptr(target, tag, n);
    }

    // Intrinsic assignment from another polymorphic value: a DEEP copy —
    // ``b = a`` copies the value, never the association.
    poly& operator=(const poly& rhs) {
        if (this != &rhs) assign_poly(rhs);
        return *this;
    }
    poly& operator=(std::nullptr_t) {
        data = nullptr;
        type = nullptr;
        len = 0;
        return *this;
    }
    poly& operator=(null_ptr_t) {
        data = nullptr;
        type = nullptr;
        len = 0;
        return *this;
    }

    void assign_poly(const poly& rhs) {
        if (rhs.data == nullptr || rhs.type == nullptr) {
            deallocate();
            return;
        }
        assign_tagged(rhs.data, rhs.type, rhs.stretch());
    }

    // Deep copy of a value whose dynamic type is a RUN-TIME fact held by the
    // caller's descriptor (a ``class(t)`` source reached through a
    // ``class(*)`` assignment or an ``ALLOCATE(x, SOURCE=y)``).  The clone
    // goes through the tag, so an object whose dynamic type is a DESCENDANT
    // of the tag's declared parent is copied whole rather than sliced — the
    // same operation ``assign_poly`` performs, with the tag supplied by the
    // source descriptor instead of by another ``poly``.
    void assign_tagged(const void* src, const poly_type* tag, size_t n) {
        if (src == nullptr || tag == nullptr || tag->clone == nullptr) {
            deallocate();
            return;
        }
        void* fresh = tag->clone(src, n);
        if (fresh == nullptr) {
            deallocate();
            return;
        }
        if (data != nullptr && type != nullptr) type->destroy(data, stretch());
        data = fresh;
        type = tag;
        len = n;
        owns = true;
    }

    // Intrinsic assignment from a CONCRETE value at the authority that knows
    // its dynamic type.  The tag and the CHARACTER length are supplied by
    // the lowering, which reads them off the value's Fortran declaration.
    template<typename T>
    void assign_value(const T& v, const poly_type* tag, size_t n) {
        using E = typename poly_elem<std::decay_t<T>>::type;
        void* fresh;
        if constexpr (std::is_same_v<E, char>) {
            // A CHARACTER value's storage is the flat buffer the native
            // descriptor points at (data + len), padded/truncated.
            const size_t el = (n == POLY_LEN_FROM_VALUE)
                                  ? poly_value_len(v) : n;
            char* d = new char[el > 0 ? el : 1]();
            const char* sp = poly_char_ptr(v);
            const size_t plen = poly_value_len(v);
            const size_t cp = plen < el ? plen : el;
            if (cp) std::memcpy(d, sp, cp);
            for (size_t k = cp; k < el; ++k) d[k] = ' ';
            fresh = d;
        } else {
            fresh = new E(v);
        }
        if (data != nullptr && type != nullptr) type->destroy(data, stretch());
        data = fresh;
        type = tag;
        len = (n == POLY_LEN_FROM_VALUE) ? poly_value_len(v) : n;
        owns = true;
    }
};

// ``poly`` IS an ABI descriptor (see the header comment): it crosses as the
// descriptor's ADDRESS, never as its data field.
template <>
struct is_abi_descriptor<poly> : std::true_type {};

// An UNLIMITED-POLYMORPHIC object (``f2c::poly``) is itself the descriptor a
// ``class(*)`` dummy takes, tag included — there is no ``class_desc<U>`` to
// build, because U is a run-time fact.  Forward it the same way the
// finite-polymorphic forms are forwarded: by reference when the caller owns
// the object (an element of a polymorphic array, an actual named entity), by
// value for a temporary, whose lifetime covers the full call expression.
inline poly& make_class_desc_tagged(poly& src) {
    return src;
}
inline poly make_class_desc_tagged(const poly& src) {
    return src;
}

// MOVE_ALLOC(FROM, TO) where TO is a ``class(t)`` entity (F2018 16.9.137):
// the allocation AND its dynamic type are TRANSFERRED — TO takes FROM's
// storage and tag, FROM is left deallocated, and nothing is copied.  A
// concrete FROM's declared type IS its dynamic type, which the caller passes
// as the token; a polymorphic one carries it in its own descriptor, so the
// second overload takes none.
template<typename F, typename T>
inline void class_move_alloc_class(F& from, class_desc<T>& to,
                                   const poly_type* tag) {
    to.deallocate();
    if constexpr (std::is_same_v<std::decay_t<F>, class_desc<T>>) {
        to.data = from.ptr();
        to.type_info = from.type_info;
    } else {
        to.data = static_cast<T*>(static_cast<void*>(from.data()));
        to.type_info = tag;
    }
    if (allocated(from)) from.nullify();
}

template<typename F, typename T>
inline void class_move_alloc_class(F& from, class_desc<T>& to) {
    to.deallocate();
    to.data = from.data;
    to.type_info = from.type_info;
    from.nullify();
}

// MOVE_ALLOC with the FINITE polymorphic descriptor on either side.
template<typename F, typename T>
inline void class_move_alloc(F& from, class_desc<T>& to,
                             const poly_type* tag) {
    class_move_alloc_class(from, to, tag);
}

template<typename F, typename T>
inline void class_move_alloc(F& from, class_desc<T>& to) {
    class_move_alloc_class(from, to);
}

// MOLD= from an UNLIMITED polymorphic operand: its dynamic type is the one
// its own descriptor holds (F2018 9.7.1.2), which is the only place that
// fact lives.  Declared here, after ``poly``, for that reason.
template<typename T>
inline void class_desc_mould_from_poly(class_desc<T>& dst, const poly& src) {
    dst.resize_as(src.type);
}

// A descriptor for a concrete actual bound to a ``class(*)`` dummy.  The
// temporary lives until the end of the full call expression (``f2c_arg``
// hands over its address), exactly like a native caller's stack descriptor.
template<typename T>
inline poly make_poly(const T& v, const poly_type* tag,
                      size_t n = POLY_LEN_FROM_VALUE) {
    poly p;
    p.assign_value(v, tag,
                   n == POLY_LEN_FROM_VALUE ? poly_value_len(v) : n);
    return p;
}

// Assignment of a concrete value into an existing polymorphic object.
template<typename T>
inline void poly_assign(poly& p, const T& v, const poly_type* tag,
                        size_t n = POLY_LEN_FROM_VALUE) {
    p.assign_value(v, tag,
                   n == POLY_LEN_FROM_VALUE ? poly_value_len(v) : n);
}

// Assignment from another polymorphic value (deep copy).
inline void poly_assign(poly& p, const poly& v) { p.assign_poly(v); }

// Assignment from a FINITE polymorphic value (``class(t)`` — a
// ``class_desc<T>`` whose dynamic type may be a descendant of ``T``).  The
// dynamic type is a RUN-TIME fact the source descriptor already carries, so
// no token is asked of the caller: the copy goes through the source's tag
// (exactly as ``class_desc::assign_from`` copies one).  An untagged source
// falls back to its DECLARED type — the only type such a descriptor knows.
template<typename T>
inline void poly_assign(poly& p, const class_desc<T>& v) {
    p.assign_tagged(v.data, v.type_info ? v.type_info : tag_of<T>(), 1);
}

// MOVE_ALLOC(FROM, TO) where TO is unlimited polymorphic (F2018 16.9.137):
// TO takes FROM's value AND its allocation, and the value's dynamic type is
// FROM's declared type — which the runtime cannot derive from the C++ type
// alone, so the lowering passes the token.
template<typename F>
inline void poly_move_alloc(F& from, poly& to, const poly_type* tag) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    poly_assign(to, from, tag);
    from.deallocate();
}

// MOVE_ALLOC(FROM, TO) where the SOURCE is itself unlimited polymorphic:
// its dynamic type travels in its OWN descriptor, so no token is needed and
// none could be built (the value's type is a run-time fact).  The
// allocation is TRANSFERRED, not copied — TO takes FROM's storage and FROM
// is left deallocated (F2018 16.9.137).
inline void poly_move_alloc(poly& from, poly& to) {
    if (&from == &to) return;
    if (from.data == nullptr || from.type == nullptr) {
        to.deallocate();
        return;
    }
    to.deallocate();
    to.bind_from(from);
    to.owns = true;
    from.owns = false;          // the storage now belongs to TO
    from.deallocate();
}

// ── The array surface every polymorphic path reads ────
// These traits and helpers sit ABOVE ``poly_array`` because its member
// ``assign_from`` calls them.  C++ resolves an unqualified call in a class
// TEMPLATE's member at two points (definition and instantiation), but the
// second point is argument-dependent only: a source whose element type is
// not in ``f2c`` (any derived type of the program under conversion) finds
// nothing, so a definition seen only AFTER ``poly_array`` is invisible
// (measured: gap_dg_assumed_rank_21 -- "'poly_arr_of' was not declared in
// this scope, and no declarations were found by argument-dependent
// lookup").  Their own dependencies (``poly_elem``, ``poly_value_len``)
// are above this point already.
//
// The array-shaped surface the view builder reads, whichever container the
// actual is: an owning ``arr`` answers ``to_arr()`` with itself, while a
// ``ptr_array``/descriptor answers the same members directly.
template<typename A, typename = void>
struct poly_has_to_arr : std::false_type {};
template<typename A>
struct poly_has_to_arr<A, std::void_t<decltype(
    std::declval<const A&>().to_arr())>> : std::true_type {};

// A native-descriptor mirror (``fortran_array``) spells its element pointer
// ``base()`` and its own ``to_arr()`` is a COPY.  Taking the copy would leave
// the view pointing at a temporary that dies with this expression, so the
// pointer accessor is preferred whenever the object has one.
template<typename A, typename = void>
struct poly_has_base : std::false_type {};
template<typename A>
struct poly_has_base<A, std::void_t<decltype(
    std::declval<const A&>().base())>> : std::true_type {};

// The element pointer of the object ``poly_arr_of`` returned.
// Whether the object's ``to_arr()`` hands back the storage ITSELF (a
// reference — ``arr`` returns ``*this``) rather than a materialized copy (a
// section view returns a value).  A pointer into a copy dies with the full
// expression, so only a reference may back a non-owning view.
template<typename A, typename = void>
struct poly_to_arr_is_ref : std::false_type {};
template<typename A>
struct poly_to_arr_is_ref<A, std::void_t<decltype(
    std::declval<const A&>().to_arr())>>
    : std::is_reference<decltype(std::declval<const A&>().to_arr())> {};

// The element STRIDE of an array object, in elements — the sibling of
// ``elem_ptr_of`` for the other fact a CALLER-built descriptor cannot read
// from the type.
//
// Fortran associates an assumed-shape dummy with the actual's elements
// DIRECTLY (F2018 15.5.2.4 — no copy), and a POINTER may designate a stepped
// SECTION (``p => a(1:10:3)``), so the descriptor the caller builds must
// carry the actual's stride.  ``fortran_array::from_contiguous`` states 1 by
// construction, which told the callee the elements were adjacent: its
// IS_CONTIGUOUS read back TRUE and every element walk stepped ONE element
// instead of three (measured: gap_dg_is_contiguous_4's ``p => m(1::3)``,
// where gfortran answers FALSE and reads m(1), m(4), m(7)).
//
// Which objects state a stride is a property of the OBJECT, exactly like
// ``elem_ptr_of``'s accessor: ``ptr_array`` answers ``elem_stride()`` (1 for
// every contiguous association, the step for a strided one), and every other
// representation here is dense by construction and answers 1.
template<typename A, typename = void>
struct poly_has_elem_stride : std::false_type {};
template<typename A>
struct poly_has_elem_stride<A, std::void_t<decltype(
    std::declval<const A&>().elem_stride())>> : std::true_type {};

template<typename A>
inline ptrdiff_t elem_stride_of(const A& a) {
    if constexpr (poly_has_elem_stride<A>::value) {
        return static_cast<ptrdiff_t>(a.elem_stride());
    } else {
        return 1;
    }
}

// The object whose storage a view may point at: one that states its own
// element pointer (``base()``, the native descriptor mirror), whose
// ``to_arr()`` is the object itself, or — the third case — a container that
// STATES ITS ASSOCIATION: ``elem_stride()`` beside ``data()`` is exactly the
// shape of an object whose storage belongs to someone else and which knows
// how far apart its elements are (``ptr_array``).  Such an object's
// ``to_arr()`` is a dense COPY, and taking it made a polymorphic view of a
// POINTER a copy of the association instead of the association itself: the
// callee's ``is_contiguous`` then answered TRUE for a stride-3 association
// and a write through the dummy never reached the caller's elements, while
// F2018 15.5.2.4 makes the dummy denote the actual's own elements
// (measured: gap_dg_is_contiguous_4's ``sub_star``).
template<typename A>
struct poly_storage_in_place
    : std::integral_constant<bool,
          poly_has_base<A>::value || poly_to_arr_is_ref<A>::value
          || poly_has_elem_stride<A>::value> {};

template<typename A>
inline const void* poly_data_of(const A& a) {
    if constexpr (poly_has_base<A>::value) {
        return static_cast<const void*>(a.base());
    } else {
        return static_cast<const void*>(a.data());
    }
}

// The element pointer of *a*, with its ELEMENT TYPE — the typed sibling of
// ``poly_data_of``, for a caller that must hand a ``T*`` to something
// (``fortran_array::from_contiguous`` and its siblings).
//
// WHY THIS EXISTS, and why a lowering site must not answer it itself: whether
// an array object spells its element pointer ``base()`` or ``data()`` is a
// property of the OBJECT, and the two cases are indistinguishable from the
// Fortran declaration — an assumed-shape dummy and an owning ALLOCATABLE local
// are both ``f2c::array<T,N,f2c::abi>`` (so ``base()``), while a parenthesized
// expression, an ``arr`` and a section view answer ``data()``.  A lowering
// site that picked from a TYPE therefore guessed, and guessed wrong on any
// actual whose HIR type and lowered object disagree — measured both ways:
// a descriptor that received ``.data()`` ("expression cannot be used as a
// function", twenty-two sites) and an ``f2c::arr`` that received ``.base()``
// ("'struct f2c::arr<float, 1>' has no member named 'base'",
// gap_dg_zero_sized_14).
//
// Asking the OBJECT removes the choice: ``if constexpr`` on the same
// ``poly_has_base`` trait every other poly_ helper uses, so the answer is
// decided by C++ overload resolution at compile time and no Python site can
// disagree with it.
template<typename A>
inline auto elem_ptr_of(A& a) {
    if constexpr (poly_has_base<A>::value) {
        return a.base();
    } else {
        return a.data();
    }
}
template<typename A>
inline auto elem_ptr_of(const A& a) {
    if constexpr (poly_has_base<A>::value) {
        return a.base();
    } else {
        return a.data();
    }
}

template<typename A>
inline decltype(auto) poly_arr_of(const A& src) {
    if constexpr (poly_has_base<A>::value) {
        return (src);
    } else if constexpr (poly_has_elem_stride<A>::value) {
        // An object that STATES ITS ASSOCIATION (``ptr_array``: ``data()``
        // plus ``elem_stride()``) is already the array the descriptor
        // describes — its ``to_arr()`` is a dense COPY, and taking it both
        // lost the stride and pointed the descriptor at a temporary that
        // dies at the end of this expression (F2018 15.5.2.4 makes the
        // dummy denote the actual's own elements).
        return (src);
    } else if constexpr (poly_has_to_arr<A>::value) {
        return src.to_arr();
    } else {
        return (src);
    }
}

// The FIRST element of the object ``poly_arr_of`` returned — the source of
// the storage-unit type ``assign_from`` derives (``base()`` for a
// native-descriptor mirror, ``data()`` for an ``arr``/view).
template<typename A>
inline decltype(auto) poly_first_ref(const A& a) {
    if constexpr (poly_has_base<A>::value) {
        return a.base()[0];
    } else {
        return a.data()[0];
    }
}

// A view of a flat CHARACTER buffer (``fstrs_view``) states its element
// length directly; every other array states it through its element type.
template<typename A, typename = void>
struct poly_has_len_fn : std::false_type {};
template<typename A>
struct poly_has_len_fn<A, std::void_t<decltype(
    std::declval<const A&>().len())>> : std::true_type {};

// The element COUNT of the object ``poly_arr_of`` returned — ``arr`` and the
// views spell it ``capacity()``, the native descriptor mirror ``size()``.
template<typename A>
inline size_t poly_count_of(const A& a) {
    if constexpr (poly_has_base<A>::value) {
        return static_cast<size_t>(a.size());
    } else {
        return static_cast<size_t>(a.capacity());
    }
}

template<typename A>
inline size_t poly_first_elem_len(const A& a) {
    if (poly_count_of(a) == 0) return 0;
    if constexpr (poly_has_len_fn<A>::value) {
        return a.len();
    } else if constexpr (poly_has_base<A>::value) {
        return poly_value_len(a.base()[0]);
    } else {
        return poly_value_len(a.data()[0]);
    }
}

// ── The unlimited-polymorphic ARRAY descriptor ─────────────────
//
// A class(*) array's dynamic type is shared by all its elements (F2018
// 7.3.2.2), so one tag describes the whole array.  ``_data`` is a dense,
// column-major buffer: ``stride()`` bytes per element, where a CHARACTER
// element is ``len`` characters.  The rank is a STATIC fact from the
// declaration (``template<int N>``); extents and lower bounds are run-time
// values.
template<int N>
struct poly_array {
    void* _data = nullptr;
    const poly_type* type = nullptr;
    size_t len = 0;                 // CHARACTER element length
    // The rank this descriptor DESCRIBES.  ``N`` is the rank its TYPE states,
    // and the two differ for exactly one declaration: an ASSUMED-RANK
    // ``class(*), dimension(..)`` dummy, whose rank is the ACTUAL's and
    // therefore a run-time fact (``poly_array<0>`` — the rank-erased form,
    // F2018 8.5.8.7).  Same rule ``fortran_array<T,0>`` states with its
    // descriptor header: the object answers the question the type cannot.
    // Placed BEFORE ``_ext`` so its offset is the same for every N — the
    // callee binds ``poly_array<0>`` while the caller built ``poly_array<R>``.
    int _rank = N;
    // The SHAPE area, sized for the MAXIMUM rank in EVERY form.  A
    // rank-erased descriptor (``poly_array<0>``, what an assumed-rank
    // ``class(*)`` dummy binds) has no compile-time rank, so its ``N`` is 0
    // and an ``_ext[N]`` array would have no entries at all — every
    // ``for (int d = 0; d < N; ++d)`` below then wrote NOTHING, so an
    // intrinsic assignment through the dummy left the caller's extents
    // unset (measured: gap_dg_PR100103's ``bar_u`` compared against an
    // 11-element array and reported every element different, STOP 6).
    // Sizing both arrays the same for every N keeps the member prefix
    // identical, which is what lets the callee reinterpret the caller's
    // object, and lets an accessor index by the OBJECT's rank.
    ptrdiff_t _ext[N > 0 ? N : f2c_max_rank] = {};
    ptrdiff_t _lb[N > 0 ? N : f2c_max_rank] = {};
    bool has_lower = false;         // false → all lower bounds are 1
    bool owns = true;               // false for an association / a view
    // The ELEMENT STEP along dimension 0, in elements.  1 for a dense
    // descriptor (an allocation, a whole array, a materialized copy) and the
    // section's step for an ASSOCIATION with a stepped section
    // (``class(*), pointer :: p(:); p => v(1:10:3)`` — F2018 9.7.1 R927).
    // Fortran associates such an actual with an assumed-shape dummy DIRECTLY
    // (15.5.2.4), so the caller's descriptor must state it: without the field
    // the callee's IS_CONTIGUOUS read TRUE and every element walk stepped one
    // element instead of three (measured: gap_dg_is_contiguous_4's
    // ``sub_star``).  Placed with the other scalar members, before ``_ext``,
    // so its offset is the same for every N — the same requirement ``_rank``
    // states above, since a rank-erased dummy binds the caller's object.
    ptrdiff_t _stride = 1;

    // The container's rank as a value, mirroring ``arr::_f2c_rank`` /
    // ``fortran_array::rank()``: the two spellings the shared rank inquiry
    // (``f2c::_f2c_array_rank``) reads, so SELECT RANK over a polymorphic
    // array asks the object instead of needing a new case at the call site.
    // A fixed-rank form answers from the template parameter (the same
    // authority ``fortran_array::rank`` uses); only the rank-erased form
    // reads the header field.
    static constexpr int _f2c_rank = N;
    int rank() const {
        return N > 0 ? N : static_cast<int>(_rank);
    }

    // The descriptor's storage, named as every other array container names
    // it, so the shared result/composer helpers can take it.  ``shape()``
    // is the other member ``f2c::result_slot`` reads.
    void* data() const { return _data; }
    std::array<int, N> shape() const {
        std::array<int, N> r{};
        for (int d = 0; d < N; ++d) r[d] = static_cast<int>(_ext[d]);
        return r;
    }

    // The number of dimension entries THIS OBJECT carries.  A fixed-rank
    // form's answer is its template parameter; the rank-erased form reads
    // the header field the caller's own object wrote (``_rank`` sits at one
    // offset for every N, and the caller always builds a fixed-rank one).
    // Every shape walk below counts with this, never with ``N``: ``N == 0``
    // would make each of them a no-op, which is how a rank-erased dummy's
    // assignment wrote no extents at all.
    int _nd() const { return N > 0 ? N : (static_cast<int>(_rank) > 0
                                          ? static_cast<int>(_rank) : 0); }

    bool allocated() const { return _data != nullptr; }

    // IS_CONTIGUOUS's answer for this descriptor (F2018 16.9.96): its
    // elements are adjacent exactly when the recorded step is 1.  The one
    // fact the caller's association states, kept here rather than assumed.
    bool contiguous() const { return _stride == 1; }
    // The step every element walk below (and the shared element-pointer
    // helper) steps by — one spelling, so a reader and an accessor cannot
    // disagree about the layout.
    ptrdiff_t elem_stride() const { return _stride; }

    size_t capacity() const {           // element count (SIZE)
        if (_data == nullptr) return 0;
        size_t n = 1;
        for (int d = 0; d < _nd(); ++d) n *= static_cast<size_t>(_ext[d]);
        return n;
    }
    size_t count() const { return capacity(); }
    size_t extent(int d) const { return static_cast<size_t>(_ext[d]); }
    ptrdiff_t lbound(int d) const { return _lb[d]; }
    ptrdiff_t ubound(int d) const { return _lb[d] + _ext[d] - 1; }

    // The STRIDE of one element in the buffer: a CHARACTER element is
    // ``len`` characters, everything else is one storage element.
    size_t stride() const {
        return (type && type->category == poly_character)
                   ? len : (type ? type->size : 0);
    }

    // The buffer's size in BYTES — what the allocation hooks take.
    size_t bytes() const { return capacity() * stride(); }

    void deallocate() {
        if (_data != nullptr && type != nullptr && owns) {
            type->destroy_array(_data);
        }
        _data = nullptr;
        type = nullptr;
        len = 0;
        for (int d = 0; d < _nd(); ++d) { _ext[d] = 0; _lb[d] = 1; }
        has_lower = false;
    }

    // ALLOCATE(x(dims)): the dynamic type is unchanged (an untyped ALLOCATE
    // of class(*) requires MOLD/SOURCE, which is the assign_from path).
    int resize(std::initializer_list<ptrdiff_t> dims) {
        if (_data != nullptr && type != nullptr && owns) {
            type->destroy_array(_data);
        }
        _data = nullptr;
        const int nd = _nd();
        int d = 0;
        for (ptrdiff_t e : dims) { if (d < nd) { _ext[d] = e; _lb[d] = 1; } ++d; }
        for (; d < nd; ++d) { _ext[d] = 1; _lb[d] = 1; }
        has_lower = false;
        if (type != nullptr) _data = type->alloc_array(bytes());
        return 0;
    }

    void set_lbound(int d, ptrdiff_t v) {
        if (d >= 0 && d < _nd()) { _lb[d] = v; has_lower = true; }
    }

    void set_type(const poly_type* t, size_t n = 0) { type = t; len = n; }

    // Intrinsic assignment / ALLOCATE(..., SOURCE=) from the SAME
    // polymorphic shape: deep copy; tag and shape follow the source.
    void assign_poly(const poly_array& rhs) {
        if (this == &rhs) return;
        if (rhs._data == nullptr || rhs.type == nullptr) {
            deallocate();
            return;
        }
        void* fresh = rhs.type->clone_array(rhs._data, rhs.bytes());
        if (_data != nullptr && type != nullptr && owns) {
            type->destroy_array(_data);
        }
        _data = fresh;
        type = rhs.type;
        len = rhs.len;
        for (int d = 0; d < _nd(); ++d) {
            _ext[d] = rhs._ext[d];
            _lb[d] = rhs._lb[d];
        }
        has_lower = rhs.has_lower;
        owns = true;
    }

    poly_array& operator=(const poly_array& rhs) {
        assign_poly(rhs);
        return *this;
    }

    // ``p => q`` between two polymorphic ARRAY descriptors: share the
    // storage and its tag, allocate nothing (F2018 10.2.2).
    void bind_from(const poly_array& src) {
        _data = src._data;
        type = src.type;
        len = src.len;
        for (int d = 0; d < _nd(); ++d) {
            _ext[d] = src._ext[d];
            _lb[d] = src._lb[d];
        }
        has_lower = src.has_lower;
        owns = false;
    }

    // Intrinsic assignment from a TYPED array.  The tag and the CHARACTER
    // element length are the DECLARATION's facts and arrive from the
    // lowering, the layer that knows the source's Fortran type.
    template<typename A>
    void assign_from(const A& src, const poly_type* tag,
                     size_t elen = POLY_LEN_FROM_VALUE) {
        const auto& a = poly_arr_of(src);
        // The element as the container STORES it (``fstring<N>`` for a
        // CHARACTER array, the fundamental for anything else) and its
        // polymorphic STORAGE unit.  Read through the container's own
        // element pointer: a native-descriptor mirror spells it ``base()``
        // and has no ``data()`` member.
        using CE = std::decay_t<decltype(poly_first_ref(a))>;
        using SE = typename poly_elem<CE>::type;
        const size_t n = poly_count_of(a);
        if (_data != nullptr && type != nullptr && owns) {
            type->destroy_array(_data);
        }
        type = tag;
        // The storage allocated below is DENSE (this copy is
        // element-by-element), so the descriptor states that whatever the
        // SOURCE's association was — a materialized copy is contiguous by
        // construction (F2018 15.5.5.2's temporary).
        _stride = 1;
        len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(a)
                                            : elen;
        // The SHAPE's rank: this object's when it has a compile-time one,
        // else the SOURCE's — a rank-erased dummy takes the array's rank
        // from the array it is assigned (F2018 10.2.1.3 makes the
        // allocatable take the expression's shape, rank included).
        const int nd = N > 0 ? N
                             : static_cast<int>(_f2c_array_rank(a));
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd; ++d) {
            _ext[d] = static_cast<ptrdiff_t>(a.extent(d));
            _lb[d] = static_cast<ptrdiff_t>(a.lbound(d));
        }
        // A rank-erased object may be assigned a LOWER-rank array than the
        // last one it held, so the entries past the new rank are cleared.  A
        // fixed-rank object's arrays hold exactly N entries and have nothing
        // past them to touch.
        if constexpr (N == 0) {
            for (int d = nd; d < f2c_max_rank; ++d) { _ext[d] = 0; _lb[d] = 1; }
        }
        has_lower = true;
        if constexpr (std::is_same_v<SE, char>) {
            // Flat CHARACTER buffer: each element is ``len`` characters,
            // blank-padded/truncated (Fortran's assignment rule).
            const size_t el = len;
            char* d = new char[(n * el) > 0 ? (n * el) : 1]();
            const CE* s = static_cast<const CE*>(poly_data_of(a));
            for (size_t i = 0; i < n; ++i) {
                const char* p = poly_char_ptr(s[i]);
                const size_t plen = poly_value_len(s[i]);
                const size_t cp = plen < el ? plen : el;
                if (cp) std::memcpy(d + i * el, p, cp);
                for (size_t k = cp; k < el; ++k) d[i * el + k] = ' ';
            }
            _data = d;
        } else {
            SE* d = new SE[n > 0 ? n : 1]();
            const CE* s = static_cast<const CE*>(poly_data_of(a));
            for (size_t i = 0; i < n; ++i) d[i] = s[i];
            _data = d;
        }
        owns = true;
    }

    // MOLD= from a TYPED array (F2018 9.7.1.2): the target takes the
    // operand's SHAPE and the tag it names, and NONE of the operand's value
    // — the storage is allocated and left uninitialized, exactly as a bare
    // ``ALLOCATE(x(dims))`` leaves it.  Stated beside ``assign_from`` because
    // the two differ in ONE thing (the copy), so a reader can see the rule
    // rather than a second shape derivation.
    //
    // The tag and CHARACTER element length arrive from the lowering for the
    // same reason they do there: the operand's Fortran type is the
    // lowering's fact.
    template<typename A>
    void mould_from(const A& src, const poly_type* tag,
                    size_t elen = POLY_LEN_FROM_VALUE) {
        const auto& a = poly_arr_of(src);
        if (_data != nullptr && type != nullptr && owns) {
            type->destroy_array(_data);
        }
        type = tag;
        // The storage this allocates is DENSE — MOLD= copies no value, it
        // just takes the operand's TYPE PARAMETERS and shape — so the
        // descriptor states that whatever the source's association was.
        _stride = 1;
        len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(a) : elen;
        // The rank: this object's when it has a compile-time one, else the
        // SOURCE's — a rank-erased target takes the rank of the array it was
        // moulded from, exactly as ``assign_from`` states.
        const int nd = N > 0 ? N : static_cast<int>(_f2c_array_rank(a));
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd; ++d) {
            _ext[d] = static_cast<ptrdiff_t>(a.extent(d));
            _lb[d] = static_cast<ptrdiff_t>(a.lbound(d));
        }
        if constexpr (N == 0) {
            for (int d = nd; d < f2c_max_rank; ++d) { _ext[d] = 0; _lb[d] = 1; }
        }
        has_lower = true;
        _data = type->alloc_array(bytes());
        owns = true;
    }

    // MOLD= from ANOTHER polymorphic array: the operand's dynamic type is a
    // run-time fact its own descriptor states, so the tag travels with it
    // and nothing about the operand's value does.
    void mould_from(const poly_array& src) {
        mould_from(src, src.type, src.len);
    }

    // A scalar ELEMENT as a non-owning ``poly`` (``a(i)`` outside a guard):
    // shares the element's storage and tag, so passing it to a class(*)
    // dummy, or copying it, is the same value.
    template<typename... I>
    poly element(ptrdiff_t i1, I... rest) const {
        const ptrdiff_t idx[] = {i1, static_cast<ptrdiff_t>(rest)...};
        ptrdiff_t off = 0, step = 1;
        for (int d = 0; d < N; ++d) {
            off += (idx[d] - _lb[d]) * step;
            step *= _ext[d];
        }
        poly r;
        // ``off`` counts ELEMENTS along the association's own walk; a stepped
        // association's elements are ``_stride`` of them apart, so the byte
        // offset scales with the step (the dense case is the same product
        // with 1).
        r.data = static_cast<char*>(_data)
                 + static_cast<size_t>(off) * stride()
                   * static_cast<size_t>(_stride);
        r.type = type;
        r.len = len;
        r.owns = false;
        return r;
    }

    // A SECTION of a rank-1 polymorphic array — ``a(lo:hi[:st])``.
    poly_array<1> slice(std::initializer_list<int> il) const {
        static_assert(N == 1, "poly_array::slice is rank-1 only");
        auto it = il.begin();
        int lo = il.size() >= 1 ? it[0] : 1;
        int hi = il.size() >= 2 ? it[1] : lo;
        int st = il.size() >= 3 && it[2] ? it[2] : 1;
        const int lb = static_cast<int>(_lb[0]);
        poly_array<1> r;
        r.type = type;
        r.len = len;
        r._lb[0] = 1;
        r.has_lower = false;
        // The step an ELEMENT of this association is away from the previous
        // one, in elements of the descriptor's array: the base association
        // may itself be stepped (``p => v(1:10:3)``), and a section of it
        // scales that step rather than replacing it.
        const int out_st = st * static_cast<int>(_stride);
        if (out_st == 1) {
            r._data = static_cast<char*>(_data) +
                      static_cast<size_t>(lo - lb) * stride()
                        * static_cast<size_t>(_stride);
            r._ext[0] = hi - lo + 1;
            r._stride = 1;
            r.owns = false;
        } else {
            const int n = (hi - lo) / st + 1;
            r._ext[0] = n;
            const size_t esz = stride();
            char* buf = static_cast<char*>(
                type->alloc_array(static_cast<size_t>(n) * esz));
            for (int i = 0; i < n; ++i) {
                std::memcpy(buf + static_cast<size_t>(i) * esz,
                            static_cast<char*>(_data) +
                                static_cast<size_t>((lo - lb) + i * st)
                                * esz * static_cast<size_t>(_stride),
                            esz);
            }
            r._data = buf;
            // The copy above is ELEMENT BY ELEMENT into adjacent storage, so
            // the result is dense whatever the source's association was.
            r._stride = 1;
            r.owns = true;
        }
        return r;
    }

    // Fortran SUBSCRIPT notation, the protocol every array container in this
    // runtime states: ``s({lo, hi[, st]})`` is the brace section ``slice``
    // already implements, and an ELIDED bound is one of the open-bound tags
    // — each resolved here against this object's own span, exactly as
    // ``ptr_array``'s overloads resolve them.  A designator of a ``class``
    // array therefore lowers to the same spelling as one of any other array;
    // without the call operator the emitted ``this_(f2c::sec::from(ic))``
    // had no candidate (measured: gap_dg_pointer_array_4).
    poly_array<1> operator()(std::initializer_list<int> il) const {
        return slice(il);
    }
    poly_array<1> operator()(all_bound) const {
        return slice({static_cast<int>(_lb[0]),
                      static_cast<int>(_lb[0] + _ext[0] - 1)});
    }
    poly_array<1> operator()(upto_bound t) const {
        return slice({static_cast<int>(_lb[0]), t.hi});
    }
    poly_array<1> operator()(from_bound t) const {
        return slice({t.lo, static_cast<int>(_lb[0] + _ext[0] - 1)});
    }

    // The CHARACTER view: an element length that is a run-time value is
    // exactly what ``fstrs_view`` carries.
    fstrs_view char_view() const {
        return fstrs_view(static_cast<char*>(_data), len, _ext, N);
    }

    // A TYPED view over the storage — what a SELECT TYPE branch binds the
    // associate name to (F2018 11.1.3: inside the branch the name has the
    // guard's declared type).
    template<typename T>
    arr<T, N> view() const {
        std::array<int, N> dims, lbs;
        for (int d = 0; d < N; ++d) {
            dims[d] = static_cast<int>(_ext[d]);
            lbs[d] = static_cast<int>(_lb[d]);
        }
        // The association's own ELEMENT STEP travels into the view: a
        // SELECT TYPE branch's associate name designates the SAME elements
        // the selector does (F2018 11.1.3), so a view over a stepped
        // association must walk them, not the adjacent ones (measured:
        // gap_dg_is_contiguous_4's ``sub_star(2)``).
        return arr<T, N>(static_cast<T*>(_data), dims, lbs,
                         static_cast<int>(_stride));
    }
};

template <int N>
struct is_abi_descriptor<poly_array<N>> : std::true_type {};

// ── A POINTER ARRAY associated with a POLYMORPHIC section ──
// ``v => this(ic:)`` where ``this`` is ``class(*), target :: this(:)``.
// Inside a SELECT TYPE branch the associate name has the BRANCH's declared
// type (F2018 11.1.3), so the polymorphic buffer is that type's storage and
// the association takes the section's own bounds (1-based, F2018 9.7.1.1).
// The sibling overloads bind an ``arr`` section and a descriptor
// ``slice_view``; without this one the call had no candidate (measured:
// gap_dg_pointer_array_4).
template <typename T, int N>
inline void ptr_array_bind_section(ptr_array<T>& p, const poly_array<N>& s) {
    const std::size_t n = s.capacity();
    p.data_ = n > 0 ? static_cast<T*>(s.data()) : nullptr;
    p.size_ = n;
    p.owns_ = false;
    // A SECTION is an ASSOCIATION: the status is its own fact (F2018 16.9.160
    // p1 — a zero-SIZED target is associated with no element address), not
    // ``data_ != nullptr``.  See the arr overload in array_v2.h.
    p.assoc_ = true;
    p.stride_ = 1;
    p.lb_ = 1;
    p.lbs_[0] = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    for (int k = 0; k < N && k < 7; ++k) {
        _e[k] = static_cast<int>(s.extent(k));
        p.lbs_[k] = 1;
    }
    p.set_shape(N, _e);
}

// The ARRAY descriptor half of the array-constructor shape answer
// (``is_array_descriptor``, declared in fortran_descriptor.h beside the
// accessors it selects).  A ``poly_array`` is a sequence of elements; the
// scalar descriptors are not.
template <int N>
struct is_array_descriptor<poly_array<N>> : std::true_type {};

// MOVE_ALLOC between two unlimited-polymorphic ARRAY descriptors: the tag
// and the shape travel with the descriptor itself (the scalar overload
// above, for the rank-N case).
template<int N>
inline void poly_move_alloc(poly_array<N>& from, poly_array<N>& to) {
    if (&from == &to) return;
    if (from._data == nullptr || from.type == nullptr) {
        to.deallocate();
        return;
    }
    to.deallocate();
    to.bind_from(from);
    to.owns = true;
    from.owns = false;          // the storage now belongs to TO
    from.deallocate();
}

// MOVE_ALLOC(FROM, TO) with a CONCRETE array source and an unlimited-
// polymorphic array target (F2018 16.9.137).  Same statement as the scalar
// overload above, one rank up: TO takes FROM's allocation, shape and
// dynamic type, and FROM is left deallocated.  The dynamic type is FROM's
// DECLARED type — the token the lowering supplies, because the C++ type
// alone cannot state it.  FROM is an ABI descriptor or an owning array, so
// the transfer is spelled through the target's own ``assign_from`` (which
// reads the container's storage) and the source's own ``deallocate``.
template<typename A, int N>
inline void poly_move_alloc(A& from, poly_array<N>& to, const poly_type* tag) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to.assign_from(from, tag);
    from.deallocate();
}

// Build the descriptor a concrete array actual crosses as (a COPY: an
// array-valued actual is associated through a temporary, F2018 15.5.5.2).
template<int N, typename A>
inline poly_array<N> make_poly_array(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs = {},
        size_t elen = POLY_LEN_FROM_VALUE) {
    poly_array<N> p;
    p.assign_from(src, tag, elen);
    auto li = lbs.begin();
    for (int d = 0; d < N && li != lbs.end(); ++d) p._lb[d] = *li++;
    return p;
}

// A descriptor for a SCALAR actual bound to an ASSUMED-RANK ``class(*)``
// dummy (``class(*), dimension(..)``).  The dummy's C++ slot is the
// tag-carrying ARRAY descriptor — the rank-erased ``poly_array<0>``, whose
// rank comes from the object's header and which may describe a rank-0
// value — so a scalar crosses as that descriptor holding the value, never
// as the scalar ``poly`` above: the callee reads the slot as a
// ``poly_array<0>``, and a ``poly`` is a different object (F2018 15.5.5.2:
// the dummy's rank IS the actual's, and a scalar's rank is 0).
//
// The value is allocated from its tag, exactly as ``make_poly`` does — one
// element, no dimensions — and the descriptor reports rank 0 because
// ``_rank`` is 0 and ``capacity()`` is 1 over zero dimensions.
template<typename T>
inline poly_array<0> make_poly_scalar(const T& v, const poly_type* tag,
                                      size_t n = POLY_LEN_FROM_VALUE) {
    poly_array<0> p;
    p.set_type(tag, n == POLY_LEN_FROM_VALUE ? poly_value_len(v) : n);
    p._rank = 0;
    p.owns = true;
    poly tmp = make_poly(v, tag, n);
    // TAKEOVER, not a copy: the boxed value's storage becomes the
    // descriptor's, and the temporary gives up ownership so its destructor
    // leaves the block alone.
    p._data = tmp.data;
    tmp.data = nullptr;
    tmp.owns = false;
    return p;
}


// ``p => target`` where ``p`` is a ``CLASS(*), POINTER :: p(:)`` and the
// target is an ARRAY DESIGNATOR (F2018 10.2.2): the descriptor SHARES the
// target's storage — it allocates nothing and copies nothing — and takes
// the target's shape and lower bounds.  The tag is the target's declared
// type, supplied by the lowering (the one layer that knows it), exactly as
// the scalar ``poly::bind_ptr`` receives it.
template<int N, typename A>
inline void poly_bind_ptr(poly_array<N>& p, const A& target,
                          const poly_type* tag,
                          size_t elen = POLY_LEN_FROM_VALUE) {
    const auto& a = poly_arr_of(target);
    p._data = const_cast<void*>(poly_data_of(a));
    p.type = tag;
    p.len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(a) : elen;
    for (int d = 0; d < N; ++d) {
        p._ext[d] = static_cast<ptrdiff_t>(a.extent(d));
        p._lb[d] = static_cast<ptrdiff_t>(a.lbound(d));
    }
    p.has_lower = true;
    p.owns = false;      // the target owns its storage, not this association
}

// A NON-OWNING descriptor over an actual's own storage — the association an
// assumed-shape class(*) dummy needs (F2018 15.5.2.4: the dummy denotes the
// actual's elements, so a write through it must land on them).
//
// ``lbs`` are the DUMMY's declared lower bounds: an assumed-shape dummy
// addresses its elements as ``data[(i - lb_dummy) ...]``, so binding the
// actual's own bounds would make ``lbound(a,1)`` report the actual's
// (``y(3:6)`` handed to ``a(:)`` must answer 1).  Empty means "the actual's
// own bounds", which is what a whole-array association means.
template<int N, typename A>
inline poly_array<N> poly_array_view(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs = {},
        size_t elen = POLY_LEN_FROM_VALUE) {
    if constexpr (!poly_storage_in_place<A>::value) {
        // A SECTION (or any array value the container materializes): Fortran
        // associates it through a copy-in temporary (F2018 15.5.5.2), so the
        // descriptor owns that temporary — a pointer into a copy would dangle
        // as soon as the view was built.
        poly_array<N> r;
        r.assign_from(src, tag, elen);
        auto li0 = lbs.begin();
        for (int d = 0; d < N && li0 != lbs.end(); ++d) r._lb[d] = *li0++;
        return r;
    }
    const auto& a = poly_arr_of(src);
    poly_array<N> p;
    // The association's ELEMENT STEP travels with it: the actual may be a
    // stepped section's pointer, and F2018 15.5.2.4 makes the dummy denote
    // that actual's elements, not a dense copy of them (measured:
    // gap_dg_is_contiguous_4's ``sub_star``, where the callee answered
    // present-and-contiguous for a stride-3 association).  Read from the
    // OBJECT by the same helper the caller uses for the native descriptor —
    // one answer, two descriptors.
    p._stride = elem_stride_of(a);
    p._data = const_cast<void*>(poly_data_of(a));
    p.type = tag;
    p.len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(a)
                                          : elen;
    auto li = lbs.begin();
    for (int d = 0; d < N; ++d) {
        p._ext[d] = static_cast<ptrdiff_t>(a.extent(d));
        p._lb[d] = (li != lbs.end()) ? *li++
                                     : static_cast<ptrdiff_t>(a.lbound(d));
    }
    p.has_lower = true;
    p.owns = false;
    return p;
}

// ── Guard matching (F2018 11.1.3.3) ────────────────────────────

namespace detail {
inline bool poly_token_eq(const poly_type* have, const poly_type* guard,
                          int guard_kind) {
    if (have == guard) return true;
    if (have->category != guard->category) return false;
    if (have->category == poly_derived) return false;  // identity only
    return guard_kind == 0 || have->kind == guard_kind;
}
}  // namespace detail

// ``TYPE IS (spec)``: the dynamic type is EXACTLY the guard's.  Intrinsic
// types match by category (and KIND when the guard states one — the lowering
// passes 0 for an un-kinded spec, which matches any kind); derived types
// match the token itself, i.e. the same type declaration.
inline bool poly_type_is(const poly& p, const poly_type* guard, int guard_kind) {
    if (p.data == nullptr) return false;
    if (!poly_tag_matches(p.type)) return false;
    return detail::poly_token_eq(p.type, guard, guard_kind);
}

// ``CLASS IS (spec)``: the dynamic type is the guard's or an extension of it.
// ``guard_kind`` is the guard's KIND when it states one and 0 otherwise —
// the same rule ``poly_type_is`` uses (F2018 11.1.3.3: an un-kinded spec
// matches any kind), which is why the two predicates take the same argument
// list.
inline bool poly_class_is(const poly& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p.data == nullptr) return false;
    if (!poly_tag_matches(p.type)) return false;
    if (p.type->category != guard->category) return false;
    if (p.type->category != poly_derived) {
        // An intrinsic type extends nothing: CLASS IS is the same answer as
        // TYPE IS for it.
        return detail::poly_token_eq(p.type, guard, guard_kind);
    }
    for (const poly_type* t = p.type; t != nullptr; t = t->extends) {
        if (t == guard) return true;
    }
    return false;
}

// The array forms: the tag is the whole array's dynamic type and the rank is
// a static fact, so a RANK guard is answered by the declaration and only the
// type part is asked here.
template<int N>
inline bool poly_type_is(const poly_array<N>& p, const poly_type* guard,
                         int guard_kind) {
    if (p._data == nullptr) return false;
    if (!poly_tag_matches(p.type)) return false;
    return detail::poly_token_eq(p.type, guard, guard_kind);
}

template<int N>
inline bool poly_class_is(const poly_array<N>& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p._data == nullptr) return false;
    if (!poly_tag_matches(p.type)) return false;
    if (p.type->category != guard->category) return false;
    if (p.type->category != poly_derived) {
        return detail::poly_token_eq(p.type, guard, guard_kind);
    }
    for (const poly_type* t = p.type; t != nullptr; t = t->extends) {
        if (t == guard) return true;
    }
    return false;
}

// The FINITE polymorphic form: the same two questions asked of the
// ``class(t)`` descriptor's own tag.  A null tag is "the dynamic type is not
// known", which matches no guard and therefore selects ``class default`` —
// the same answer the matchers above give a null ``class(*)`` tag.
template<typename T>
inline bool poly_type_is(const class_desc<T>& p, const poly_type* guard,
                         int guard_kind) {
    if (p.data == nullptr) return false;
    if (!poly_tag_matches(p.type_info)) return false;
    return detail::poly_token_eq(p.type_info, guard, guard_kind);
}

template<typename T>
inline bool poly_class_is(const class_desc<T>& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p.data == nullptr) return false;
    if (!poly_tag_matches(p.type_info)) return false;
    if (p.type_info->category != guard->category) return false;
    if (p.type_info->category != poly_derived) {
        return detail::poly_token_eq(p.type_info, guard, guard_kind);
    }
    for (const poly_type* t = p.type_info; t != nullptr; t = t->extends) {
        if (t == guard) return true;
    }
    return false;
}

// ── Dynamic dispatch (DEFERRED type-bound bindings) ────────────
//
// ``o%name(...)`` where ``name`` is declared ``PROCEDURE(iface), DEFERRED``
// (F2018 R446): the binding names an INTERFACE, so which procedure the
// reference reaches is decided by the OBJECT's dynamic type (15.5.2.4) —
// the same rule SELECT TYPE applies, and answered from the same tag.  The
// walk is up the EXTENDS chain because a binding is INHERITED (7.5.1): a
// descendant that does not override ``name`` implements it at the address
// its ancestor's declaration states.
//
// One lookup for every polymorphic representation, because the question —
// "the object's dynamic type" — is one question and each representation
// keeps the tag in its own field.
inline void* poly_binding_addr(const poly_type* tag, const char* name) {
    if (tag == nullptr || name == nullptr) return nullptr;
    if (!poly_tag_matches(tag)) return nullptr;
    for (const poly_type* t = tag; t != nullptr; t = t->extends) {
        for (size_t k = 0; k < t->n_bindings; ++k) {
            if (t->bindings[k].name != nullptr
                    && std::strcmp(t->bindings[k].name, name) == 0)
                return t->bindings[k].addr;
        }
    }
    return nullptr;
}

inline void* poly_binding_addr(const poly& p, const char* name) {
    return poly_binding_addr(p.type, name);
}

template<int N>
inline void* poly_binding_addr(const poly_array<N>& p, const char* name) {
    return poly_binding_addr(p.type, name);
}

template<typename T>
inline void* poly_binding_addr(const class_desc<T>& p, const char* name) {
    // An untagged descriptor's dynamic type IS its declared type — the only
    // type such a descriptor knows (see ``class_desc::assign_from``).
    return poly_binding_addr(p.type_info ? p.type_info : tag_of<T>(), name);
}

// ── Intrinsic support ──────────────────────────────────────────

// ALLOCATED() of a polymorphic entity (F2018 16.9.16).
inline f2c_l4 allocated(const poly& p) {
    return p.data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}

// ASSOCIATED() of a polymorphic POINTER (F2018 16.9.160).  A
// ``class(*), pointer`` and a ``class(*), allocatable`` share this
// descriptor, and the two intrinsics ask the same question of it — whether
// it holds a value — exactly as ``allocated(scalar_ptr)`` and
// ``associated(scalar_ptr)`` do for the typed descriptors.  Without this
// overload the reference had no candidate (measured:
// gap_dg_unlimited_polymorphic_21/23's ``associated(e%info)``).
inline f2c_l4 associated(const poly& p) {
    return p.data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}
template<int N>
inline f2c_l4 associated(const poly_array<N>& p) {
    return p._data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}
template<int N>
inline f2c_l4 allocated(const poly_array<N>& p) {
    return p._data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}

// ALLOCATED() / ASSOCIATED() of a FINITE polymorphic entity: the same
// question about the same word (whether the descriptor designates an
// object), which is why it shares these predicates with the ``class(*)``
// descriptor above.
template<typename T>
inline f2c_l4 allocated(const class_desc<T>& p) {
    return p.data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}
template<typename T>
inline f2c_l4 associated(const class_desc<T>& p) {
    return p.data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}

// ASSOCIATED(pointer, target) — the TWO-argument inquiry (F2018 16.9.160).
// The TARGET must be "allowable as the data-target in a pointer assignment"
// (10.2.2), and a polymorphic pointer is: two pointers are associated when
// they designate the same object, which is a comparison of the descriptors'
// DATA words, never of the descriptor objects.  A disassociated operand is
// associated with nothing, so ``p`` holding a target is part of the answer
// rather than a redundant guard — the same rule the typed descriptor's
// overload states.
//
// The target is taken by ``const&`` because the reference may be an
// EXPRESSION (a function result), and binding a prvalue to the parameter is
// exactly what makes ``associated(p, f())`` expressible; its lifetime spans
// the call.
template<typename T>
inline f2c_l4 associated(const class_desc<T>& p,
                         const class_desc<T>& target) {
    return (p.data != nullptr && p.data == target.data)
               ? F2C_TRUE4 : F2C_FALSE4;
}

// LEN() of a polymorphic CHARACTER value: the descriptor's length word.
template<typename R>
inline R len(const poly& p) {
    return static_cast<R>(p.len);
}

// SHAPE() / SIZE() of a polymorphic array.
template<typename R = int, int N>
inline arr<R, 1> shape(const poly_array<N>& a) {
    arr<R, 1> r(N);
    for (int d = 0; d < N; ++d) r(d + 1) = static_cast<R>(a._ext[d]);
    return r;
}

// RANK() of a polymorphic array.  The descriptor's own answer, not the
// template parameter: a rank-erased ``poly_array<0>`` (an assumed-rank
// ``class(*), dimension(..)`` dummy) states the ACTUAL's rank, which only the
// object knows.  Stated here beside ``shape``/``size`` because it is one of
// the same family of inquiries over this descriptor.
template<int N>
inline int rank(const poly_array<N>& a) { return a.rank(); }

template<typename R = f2c_i4, int N>
inline R size(const poly_array<N>& a, int dim = 0) {
    return dim > 0 ? static_cast<R>(a._ext[dim - 1])
                   : static_cast<R>(a.capacity());
}

// SIZEOF() / STORAGE_SIZE() of a polymorphic entity — F2018 16.9.189 /
// 16.9.191.  The answer is the DYNAMIC value's storage, which is what the
// descriptor's own tag records: a CHARACTER value's is its length, anything
// else one element of the tagged type.  The generic ``size_of`` is
// ``sizeof(T)`` of the C++ object, and for a ``poly`` that object is the
// DESCRIPTOR (four words), not the value it designates — measured:
// gap_dg_pr78092's ``sizeof(arg1(1,1))`` on a ``class(*), intent(in)``
// array answered the descriptor's size instead of the INTEGER element's 4.
inline size_t size_of(const poly& p) {
    if (p.type == nullptr) return 0;
    return p.type->category == poly_character ? p.len : p.type->size;
}

inline f2c_i8 storage_size(const poly& p) {
    return static_cast<f2c_i8>(size_of(p)) * 8;
}

template<int N>
inline size_t size_of(const poly_array<N>& a) {
    return a.bytes();
}

} // namespace f2c
