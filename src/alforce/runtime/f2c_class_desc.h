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
// and is what crosses to BOTH a converted callee and a NATIVE module
// procedure:
//
//   * gfortran: 16-byte ``{ data, _vptr }`` where ``_vptr`` holds the native
//     ``__vtab_<mod>_<Type>`` pointer when a native module defines it (linked
//     via weak extern), or an f2c ``poly_type*`` token when no native vtab
//     is present.  A registered native vtab resolves back to its ``poly_type*``
//     via ``resolve_poly_tag`` so C++ ``SELECT TYPE`` and native dispatch
//     work on the exact same descriptor.
//   * ifort: 128-byte descriptor (``0x80``) matching ifort's ``class(t)``
//     and ``class(*)`` layout (``data`` at ``0x00``, ``elem_len``/``len`` at
//     ``0x08``, ``flags`` at ``0x18``, ``_dyntype`` at ``0x30``, ``_tbplist``
//     at ``0x38``, ``_info_list`` at ``0x68``, plus f2c ``type_info``/``type``
//     at ``0x78``).
//
// This is the SCALAR analogue of ``f2c::fortran_array``: a descriptor view
// whose whole value is what the native side defines, so it crosses the ABI
// by address (``is_abi_descriptor``).
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <new>
#include <utility>
#include <vector>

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

// Compile-time FNV-1a 64-bit hash for O(1) dynamic binding dispatch (0 reserved
// for empty hash-table slots).
constexpr uint64_t poly_hash_fnv1a(const char* s, size_t n) noexcept {
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < n; ++i) {
        h ^= static_cast<unsigned char>(s[i]);
        h *= 1099511628211ULL;
    }
    return h ? h : 1ULL;
}

struct poly_binding_key {
    const char* name;
    size_t len;
    uint64_t hash;

    template<size_t M>
    constexpr poly_binding_key(const char (&lit)[M]) noexcept
        : name(lit), len(M - 1), hash(poly_hash_fnv1a(lit, M - 1)) {}

    template<typename P,
             std::enable_if_t<std::is_same_v<P, const char*>
                              || std::is_same_v<P, char*>, int> = 0>
    poly_binding_key(P p) noexcept
        : name(p),
          len(p != nullptr ? std::strlen(p) : 0),
          hash(p != nullptr ? poly_hash_fnv1a(p, len) : 0) {}
};

struct poly_binding_slot {
    uint64_t hash;
    const char* name;
    size_t len;
    void* addr;
};

struct poly_binding_index {
    const poly_binding_slot* slots;
    size_t mask;
    bool unique_hashes;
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
    // The array forms take element/unit counts (``units`` is
    // ``count * char_len`` for CHARACTER, ``count`` otherwise); ``clone_array``
    // additionally accepts character length, extents, per-dimension signed
    // strides, and rank so cloning any strided descriptor produces a dense
    // deep copy.
    void (*destroy_array)(void*);
    void* (*clone_array)(const void*, size_t, size_t, const ptrdiff_t*,
                         const ptrdiff_t*, int);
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
    // A SCALAR final subroutine of this type (F2018 9.7.3.2), as the
    // ``void*`` actual it takes, or nullptr when the type declares none.
    //
    // Finalization is selected by the DYNAMIC type (F2018 7.5.6.2(1)), so a
    // polymorphic entity cannot be finalized by the call sites generated from
    // its DECLARATION: the declared type's final is the wrong one whenever an
    // element was allocated with a type-spec naming an extension.
    //
    // Only a SCALAR final (or an ELEMENTAL one, which is the same thing per
    // element — F2018 7.5.3.2) is recorded here, because that is the shape
    // the measurement supports: on gap_dg_finalize_52 gfortran runs the
    // dynamic type's final once and the inherited parent's final once FOR
    // EACH ELEMENT, and both dummies are scalars.  A RANK-N final takes a
    // whole-array descriptor, which a per-element walk cannot build — a type
    // that declares only rank-N finals records nullptr here and the caller
    // keeps the declared-type sequence it has always emitted.
    void (*finalize_scalar)(void*);
    // The WHOLE-ARRAY final subroutines of this type, as ONE hook that takes
    // the entity's rank and returns whether it ran anything (F2018
    // 7.5.6.2(1)(1) — a type may declare one final per rank, so which one
    // applies is the ENTITY's rank, a run-time fact).  ``nullptr`` when the
    // type declares no array-shaped final.
    //
    // It takes precedence over ``finalize_scalar`` for an ARRAY entity,
    // because the standard selects the final subroutine by RANK FIRST and
    // only falls back to an elemental/scalar one when no rank-matching final
    // exists.
    // ``span`` is the BYTE step between elements of the array being
    // finalized — the PARENT chain must keep it, or a parent component's
    // descriptor walk would step by ``sizeof(parent)`` through an array of
    // larger extensions (F2018 7.3.2.2).
    bool (*finalize_array)(void*, const ptrdiff_t*, const ptrdiff_t*, int,
                           size_t);
    void (*reset)(void*);
#ifdef F2C_ABI_IFORT
    const struct ifort_dyntype_t* ifort_dyntype;
    const void* const* ifort_tbplist;
    const struct ifort_info_list_t* ifort_info_list;
#else
    const void* native_vtab;
#endif
    const poly_binding_index* binding_index;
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
        scalar_delete<E>(static_cast<E*>(p));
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
        return scalar_value_new<E>(*static_cast<const E*>(p));
    }
}

template<typename T>
inline void poly_destroy_array(void* p) {
    delete[] static_cast<typename poly_elem<T>::type*>(p);
}

template<typename T>
inline void* poly_clone_array(const void* p, size_t count,
                              size_t char_len,
                              const ptrdiff_t* extents,
                              const ptrdiff_t* strides,
                              int rank) {
    using E = typename poly_elem<T>::type;
    auto elem_off = [&](size_t i) -> ptrdiff_t {
        if (strides == nullptr || rank <= 0) {
            return static_cast<ptrdiff_t>(i);
        }
        if (rank == 1) {
            return static_cast<ptrdiff_t>(i) * strides[0];
        }
        ptrdiff_t off = 0;
        size_t rem = i;
        for (int d = 0; d < rank; ++d) {
            const ptrdiff_t e = (extents != nullptr) ? extents[d] : 0;
            if (e <= 0) return 0;
            const size_t ue = static_cast<size_t>(e);
            off += static_cast<ptrdiff_t>(rem % ue) * strides[d];
            rem /= ue;
        }
        return off;
    };
    auto is_unit_dense = [&]() -> bool {
        if (strides == nullptr || rank <= 0) return true;
        ptrdiff_t run = 1;
        for (int d = 0; d < rank; ++d) {
            if (strides[d] != run) return false;
            const ptrdiff_t e = (extents != nullptr) ? extents[d] : 0;
            if (e <= 0) return true;
            run *= e;
        }
        return true;
    };
    const bool dense = is_unit_dense();
    if constexpr (std::is_same_v<E, char>) {
        const size_t total = count * char_len;
        char* d = new char[total > 0 ? total : 1]();
        if (dense) {
            if (total > 0) std::memcpy(d, p, total);
        } else if (char_len > 0) {
            const char* s = static_cast<const char*>(p);
            for (size_t i = 0; i < count; ++i) {
                const ptrdiff_t src_off = elem_off(i)
                    * static_cast<ptrdiff_t>(char_len);
                std::memcpy(d + i * char_len, s + src_off, char_len);
            }
        }
        return d;
    } else {
        E* d = new E[count > 0 ? count : 1]();
        const E* s = static_cast<const E*>(p);
        if constexpr (std::is_trivially_copyable_v<E>) {
            if (dense) {
                if (count > 0) std::memcpy(d, s, count * sizeof(E));
            } else {
                for (size_t i = 0; i < count; ++i) {
                    std::memcpy(&d[i], &s[elem_off(i)], sizeof(E));
                }
            }
        } else {
            for (size_t i = 0; i < count; ++i) {
                const E& src_elem = s[elem_off(i)];
                if constexpr (std::is_copy_assignable_v<E>) {
                    d[i] = src_elem;
                } else {
                    std::memcpy(&d[i], &src_elem, sizeof(E));
                }
            }
        }
        return d;
    }
}

template<typename T>
inline void* poly_alloc_array(size_t units) {
    using E = typename poly_elem<T>::type;
    return new E[units > 0 ? units : 1]();
}

// A DEFAULT-CONSTRUCTED element of the tag's type: the storage ALLOCATE's
// type-spec asks for, built by the type that knows its own constructor.
template<typename T>
inline void* poly_create_scalar() {
    using E = typename poly_elem<T>::type;
    if constexpr (std::is_same_v<E, char>) {
        return new char[1]();
    } else {
        return scalar_new<E>();
    }
}

template<typename T>
inline void poly_reset_scalar(void* p) {
    using E = typename poly_elem<T>::type;
    if constexpr (!std::is_same_v<E, char>
                  && std::is_default_constructible_v<E>
                  && std::is_copy_assignable_v<E>) {
        *static_cast<E*>(p) = E{};
    } else {
        (void)p;
    }
}

// A NATIVE compiler's type_info in the descriptor's second word.  See the
// header comment: null is "no dynamic type", ours is a valid token, and a
// native vtab/dyntype registered by ``poly_tag_derived`` resolves back to
// its ``poly_type*`` token; anything else is foreign and must not be
// interpreted.
inline bool poly_tag_is_ours(const void* tag) {
    if (tag == nullptr) return false;
    return static_cast<const poly_type*>(tag)->magic == POLY_TAG_MAGIC;
}

inline void poly_abort_foreign_tag() {
    std::fprintf(stderr,
                 "alforce runtime: a polymorphic type tag is not an alforce "
                 "token (unregistered native compiler type_info in the "
                 "descriptor); SELECT TYPE / dispatch over an unknown native "
                 "polymorphic actual is not supported\n");
    std::abort();
}

#ifdef F2C_ABI_IFORT
struct ifort_dyntype_t {
    const char* name;
    const ifort_dyntype_t* parent;
};

struct ifort_info_list_t {
    uint64_t count;
    uint64_t pad0;
    const void* def_init;
    uint64_t pad1;
};

template<typename T>
struct poly_ifort_type_name {
    static const char* value() { return ""; }
};

struct ifort_dyntype_entry {
    const ifort_dyntype_t* dt;
    const poly_type* tag;
};

inline std::mutex& poly_ifort_registry_mutex() {
    static std::mutex m;
    return m;
}

inline std::vector<ifort_dyntype_entry>& poly_ifort_registry() {
    static auto* reg = new std::vector<ifort_dyntype_entry>();
    return *reg;
}

inline void poly_register_ifort_dyntype(const ifort_dyntype_t* dt,
                                        const poly_type* tag) {
    if (dt == nullptr || tag == nullptr) return;
    std::lock_guard<std::mutex> lk(poly_ifort_registry_mutex());
    auto& reg = poly_ifort_registry();
    for (const auto& e : reg) {
        if (e.dt == dt) return;
    }
    reg.push_back({dt, tag});
}

inline const poly_type* poly_lookup_ifort_dyntype(const void* raw_dt) {
    if (raw_dt == nullptr) return nullptr;
    struct cache_entry { const void* key; const poly_type* val; };
    thread_local cache_entry tls_cache[4] = {};
    const size_t slot_i = (reinterpret_cast<uintptr_t>(raw_dt) >> 4) & 3u;
    if (tls_cache[slot_i].key == raw_dt && tls_cache[slot_i].val != nullptr) {
        return tls_cache[slot_i].val;
    }
    const auto* dt = static_cast<const ifort_dyntype_t*>(raw_dt);
    const poly_type* found = nullptr;
    {
        std::lock_guard<std::mutex> lk(poly_ifort_registry_mutex());
        const auto& reg = poly_ifort_registry();
        for (const auto& e : reg) {
            if (e.dt == dt) { found = e.tag; break; }
        }
        if (found == nullptr && dt->name != nullptr && dt->name[0] != '\0') {
            for (const auto& e : reg) {
                if (e.dt->name != nullptr && e.dt->name[0] != '\0'
                        && std::strcmp(e.dt->name, dt->name) == 0) {
                    found = e.tag;
                    break;
                }
            }
        }
    }
    if (found != nullptr) {
        tls_cache[slot_i] = {raw_dt, found};
    }
    return found;
}
#else
template<typename T>
struct poly_native_vtab {
    static const void* ptr() { return nullptr; }
};

struct native_vtab_entry {
    const void* nv;
    const poly_type* tag;
};

inline std::mutex& poly_native_vtab_mutex() {
    static std::mutex m;
    return m;
}

inline std::vector<native_vtab_entry>& poly_native_vtab_registry() {
    static auto* reg = new std::vector<native_vtab_entry>();
    return *reg;
}

inline void poly_register_native_vtab(const void* nv, const poly_type* tag) {
    if (nv == nullptr || tag == nullptr) return;
    std::lock_guard<std::mutex> lk(poly_native_vtab_mutex());
    auto& reg = poly_native_vtab_registry();
    for (const auto& e : reg) {
        if (e.nv == nv) return;
    }
    reg.push_back({nv, tag});
}

inline const poly_type* poly_lookup_native_vtab(const void* nv) {
    if (nv == nullptr) return nullptr;
    struct cache_entry { const void* key; const poly_type* val; };
    thread_local cache_entry tls_cache[4] = {};
    const size_t slot_i = (reinterpret_cast<uintptr_t>(nv) >> 4) & 3u;
    if (tls_cache[slot_i].key == nv && tls_cache[slot_i].val != nullptr) {
        return tls_cache[slot_i].val;
    }
    const poly_type* found = nullptr;
    {
        std::lock_guard<std::mutex> lk(poly_native_vtab_mutex());
        for (const auto& e : poly_native_vtab_registry()) {
            if (e.nv == nv) { found = e.tag; break; }
        }
    }
    if (found != nullptr) {
        tls_cache[slot_i] = {nv, found};
    }
    return found;
}
#endif

// Resolve either an f2c ``poly_type*`` token or a registered native compiler
// vtab/dyntype pointer to its ``const poly_type*``.
inline const poly_type* resolve_poly_tag(const void* raw) {
    if (raw == nullptr) return nullptr;
    if (poly_tag_is_ours(raw)) return static_cast<const poly_type*>(raw);
#ifdef F2C_ABI_IFORT
    return nullptr;
#else
    return poly_lookup_native_vtab(raw);
#endif
}

// Whether the descriptor holds an f2c token (or registered native vtab).
// An unregistered foreign (native) tag aborts instead of silently falling
// into CLASS DEFAULT.
inline bool poly_tag_matches(const void* tag) {
    if (tag == nullptr) return false;
    if (resolve_poly_tag(tag) != nullptr) return true;
    poly_abort_foreign_tag();
    return false;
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
        nullptr,
        nullptr,
        &poly_reset_scalar<T>,
#ifdef F2C_ABI_IFORT
        nullptr, nullptr, nullptr,
#else
        nullptr,
#endif
        nullptr,
    };
    return &tag;
}

// EXTENDS parent of a derived type.  ``void`` at a root.  The emitter
// specialises this beside each generated struct, so the chain is a property
// of the type declaration (the authority) and not of any call site.
template<typename T>
struct poly_parent { using type = void; };

template<typename Derived, typename Base, typename = void>
struct is_poly_extends : std::false_type {};

template<typename Derived, typename Base>
struct is_poly_extends<Derived, Base,
    std::enable_if_t<!std::is_void_v<typename poly_parent<Derived>::type>>>
    : std::conditional_t<
        std::is_same_v<typename poly_parent<Derived>::type, Base>,
        std::true_type,
        is_poly_extends<typename poly_parent<Derived>::type, Base>> {};

template<typename Derived, typename Base>
inline constexpr bool is_poly_extends_v = is_poly_extends<Derived, Base>::value;

template<typename Base, typename Derived>
inline Base& poly_upcast_ref(Derived& obj) {
    if constexpr (std::is_same_v<Derived, Base> || std::is_base_of_v<Base, Derived>) {
        return static_cast<Base&>(obj);
    } else {
        using Parent = typename poly_parent<Derived>::type;
        static_assert(!std::is_void_v<Parent>, "poly_upcast_ref: unrelated types");
        return poly_upcast_ref<Base>(static_cast<Parent&>(obj));
    }
}

// The operations a derived type implements, for the calls its dynamic type
// decides.  Defaulted empty and specialised by the emitter BESIDE THE
// STRUCT DECLARATION — the same arrangement, and for the same reason, as
// ``poly_parent``: which bindings a type has is a fact about its
// declaration, and no call site may guess it.
template<typename T>
struct poly_bindings {
    static const poly_binding* table(size_t& n) { n = 0; return nullptr; }
};

// The SCALAR final subroutine a type's declaration owes (F2018 9.7.3.2):
// defaulted to "none" and specialised by the emitter BESIDE THE STRUCT
// DECLARATION — the same arrangement, and for the same reason, as
// ``poly_parent``, ``poly_bindings`` and ``poly_finals``.  Whether a type has
// a final, and which, is a fact about its declaration; no call site may guess
// it.
template<typename T>
struct poly_final {
    static void scalar(void*) {}
    static constexpr bool has = false;
    // The whole-array finals.  ``array`` takes the entity's rank and returns
    // whether a rank-matching final ran, which is how one pointer serves a
    // type that declares one final per rank.  A rank-N final takes a
    // descriptor for the WHOLE entity, so it cannot be driven by the
    // per-element walk the scalar hook serves.
    static bool array(void*, const ptrdiff_t*, const ptrdiff_t*, int,
                      size_t) {
        return false;
    }
    static constexpr bool has_array = false;
};

// The final subroutine to record in the token: the type's own, unless it
// declares none and its PARENT does — F2018 7.5.6.2(2): finalization
// finalizes the entity with its own finals and then (if the parent extends a
// finalizable type) the parent component, so a type with no final of its own
// still inherits its ancestors' behaviour.
// The token's entry: the type's OWN scalar final, or nullptr when it declares
// none.  A type that carries only its ANCESTOR's final still finalizes
// through the parent chain at run time, so the entry is never a promoted
// ancestor's.
template<typename T>
inline void (*poly_final_scalar())(void*) {
    if constexpr (poly_final<T>::has) return &poly_final<T>::scalar;
    else return nullptr;
}

// The WHOLE-ARRAY final subroutine hook a type's declaration owes
// (F2018 7.5.6.2(1)(1)).  Separated from ``poly_final_scalar`` because the
// standard selects a final subroutine by RANK FIRST, and the two are
// consulted in that order: a rank-N entity takes its rank's hook, and the
// elemental fallback runs only when that hook declined.
template<typename T>
inline bool (*poly_final_array())(void*, const ptrdiff_t*,
                                  const ptrdiff_t*, int, size_t) {
    if constexpr (poly_final<T>::has_array) return &poly_final<T>::array;
    else return nullptr;
}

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

// The inherited type-bound bindings of a type: its PARENT's effective list
// (recursively, in the parent's own order) with this type's own bindings
// applied on top — an overridden binding replaces the parent's entry IN
// PLACE and a new binding is appended.  That is the order a native compiler's
// vtable lays the procedure-pointer components in (gfortran
// ``copy_vtab_proc_comps`` then ``add_procs_to_declared_vtab1``; ifort's
// ``_TBPLIST_PACK``), so every consumer that must present the type's
// bindings to a native compiler — the gfortran synthetic vtable below and
// the ifort tbplist — reads this ONE traversal instead of re-deriving it.
inline void poly_apply_bindings(const poly_binding* bt, size_t nb,
                                std::vector<const char*>& names,
                                std::vector<const void*>& addrs) {
    for (size_t k = 0; k < nb; ++k) {
        const char* bname = bt[k].name;
        const void* baddr = bt[k].addr;
        if (bname == nullptr) continue;
        bool replaced = false;
        for (size_t j = 0; j < names.size(); ++j) {
            if (std::strcmp(names[j], bname) == 0) {
                addrs[j] = baddr;
                replaced = true;
                break;
            }
        }
        if (!replaced) {
            names.push_back(bname);
            addrs.push_back(baddr);
        }
    }
}

inline void poly_collect_tbps(const poly_type* t,
                              std::vector<const char*>& names,
                              std::vector<const void*>& addrs) {
    if (t == nullptr) return;
    if (t->extends != nullptr) {
        poly_collect_tbps(t->extends, names, addrs);
    }
    poly_apply_bindings(t->bindings, t->n_bindings, names, addrs);
}

#ifdef F2C_ABI_IFORT
template<typename T>
inline const ifort_dyntype_t* poly_ifort_dyntype(const poly_type* parent) {
    static const ifort_dyntype_t dt = {
        poly_ifort_type_name<T>::value(),
        parent ? parent->ifort_dyntype : nullptr,
    };
    return &dt;
}

template<typename T>
inline const void* const* poly_ifort_tbplist(const poly_type* parent,
                                             const poly_binding* own_bt,
                                             size_t own_nb) {
    static auto* tbl = [&]() {
        std::vector<const char*> names;
        std::vector<const void*> addrs;
        poly_collect_tbps(parent, names, addrs);
        poly_apply_bindings(own_bt, own_nb, names, addrs);
        return new std::vector<const void*>(std::move(addrs));
    }();
    return tbl->empty() ? nullptr : tbl->data();
}

template<typename T>
inline const ifort_info_list_t* poly_ifort_infolist() {
    static const void* def_ptr = []() -> const void* {
        if constexpr (std::is_default_constructible_v<T>) {
            return static_cast<const void*>(new T());
        } else {
            return nullptr;
        }
    }();
    static const ifort_info_list_t info = { 1, 0, def_ptr, 0 };
    return &info;
}
#endif

#ifdef F2C_ABI_IFORT
#else
// The gfortran unique type string (``<module>_<Type>`` with the type name's
// first letter capitalised, ``get_unique_type_string`` in gfortran class.cc)
// of a derived type, specialised by the emitter BESIDE THE STRUCT DECLARATION
// exactly like ``poly_native_vtab``.  Its SDBM hash is the vtable's ``_hash``
// field, which a native ``SELECT TYPE`` compares.
template<typename T>
struct poly_gfortran_type_name {
    static const char* value() { return ""; }
};

// gfortran's procedure-pointer component order for this type's bindings, in
// vtable slot order, as recorded in the reference compiler's module artifact
// and emitted beside the struct declaration.  gfortran's slot order follows
// the compiler's internal type-bound symtree treap and depends on the whole
// module's parse history, so it is not derivable from the declaration; this
// table is the compiler's own answer.  Empty when the reference order was not
// available at conversion time.
template<typename T>
struct poly_gfortran_binding_order {
    static const char* const* names(size_t& n) { n = 0; return nullptr; }
};

inline int32_t poly_gfortran_type_hash(const char* c) {
    uint32_t hash = 0;
    for (; c != nullptr && *c != '\0'; ++c) {
        hash = (hash << 6) + (hash << 16) - hash
               + static_cast<unsigned char>(*c);
    }
    return static_cast<int32_t>(hash % 100000000u);
}

// The wire layout gfortran reads through a ``class(t)`` descriptor's second
// word: the fixed vtable header followed by one function-pointer component
// per specific type-bound procedure, in the order ``poly_collect_tbps``
// produces (measured against ``gfortran -S``: ``_hash`` 4 bytes + 4 pad at
// 0, ``_size`` at 8, ``_extends`` at 16, ``_def_init`` at 24, ``_copy`` at
// 32, ``_final`` at 40, ``_deallocate`` at 48, first binding at 56).
struct poly_gfortran_vtab {
    int32_t hash;
    int32_t pad;
    uint64_t size;
    const void* extends;
    const void* def_init;
    const void* copy;
    const void* final;
    const void* deallocate;
};
static_assert(sizeof(poly_gfortran_vtab) == 56,
              "gfortran vtable header is seven 8-byte words");

// gfortran emits a vtype's procedure-pointer components in the post-order of
// its type-bound-procedure symtree (``add_procs_to_declared_vtab1`` in
// class.cc), a binary search tree keyed by ``strcmp`` of the lowercased
// binding names: for a subtree over the sorted keys [lo, hi) placed at slots
// [off, off + hi - lo), the root is the last slot of that range, the keys
// below the root form the left post-order in the range's prefix, and the
// keys above it form the right post-order in the remaining prefix.
//
// ``fixed[k]`` is the slot already attributed to sorted key k (-1 unknown)
// and ``slot_key[s]`` the sorted key already placed at slot s (-1 unknown).
// ``solve`` pushes the solutions (at most two, each a sorted-key ->
// absolute-slot vector) and returns their count, or -1 when the search
// budget runs out.
struct poly_vtab_postorder {
    int n = 0;
    const int* fixed = nullptr;
    const int* slot_key = nullptr;
    int budget = 4096;

    bool range_ok(int lo, int hi, int off) const {
        const int end = off + (hi - lo);
        for (int k = lo; k < hi; ++k) {
            const int s = fixed[k];
            if (s >= 0 && (s < off || s >= end)) return false;
        }
        for (int s = off; s < end; ++s) {
            const int k = slot_key[s];
            if (k >= 0 && (k < lo || k >= hi)) return false;
        }
        return true;
    }

    int solve(int lo, int hi, int off, std::vector<std::vector<int>>& out) {
        if (budget-- <= 0) return -1;
        if (!range_ok(lo, hi, off)) return 0;
        if (lo == hi) {
            out.emplace_back(static_cast<size_t>(n), -1);
            return 1;
        }
        const int root_pos = off + (hi - lo) - 1;
        const int forced = slot_key[root_pos];
        int total = 0;
        auto try_root = [&](int r) {
            if (total < 0 || total >= 2) return;
            std::vector<std::vector<int>> left;
            const int nl = solve(lo, r, off, left);
            if (nl < 0) { total = -1; return; }
            if (nl == 0) return;
            std::vector<std::vector<int>> right;
            const int nr = solve(r + 1, hi, off + (r - lo), right);
            if (nr < 0) { total = -1; return; }
            if (nr == 0) return;
            for (const auto& a : left) {
                for (const auto& b : right) {
                    std::vector<int> sol(static_cast<size_t>(n), -1);
                    for (int k = lo; k < r; ++k)
                        sol[static_cast<size_t>(k)] = a[static_cast<size_t>(k)];
                    for (int k = r + 1; k < hi; ++k)
                        sol[static_cast<size_t>(k)] = b[static_cast<size_t>(k)];
                    sol[static_cast<size_t>(r)] = root_pos;
                    out.push_back(std::move(sol));
                    ++total;
                    if (total >= 2) return;
                }
            }
        };
        if (forced >= 0) {
            if (forced < lo || forced >= hi) return 0;
            try_root(forced);
        } else {
            for (int r = lo; r < hi; ++r) {
                if (fixed[r] >= 0) continue;
                try_root(r);
                if (total < 0 || total >= 2) break;
            }
        }
        return total;
    }
};

// Reorder the parent's effective bindings (name/address, currently in the
// declaration-merge order ``poly_collect_tbps`` produced) into the slot order
// gfortran's NATIVE vtable for that parent uses.  The parent's own vtable is
// the authority: every binding whose procedure address appears in it is put
// at that exact slot.  Bindings whose parent slot is null (DEFERRED on the
// abstract parent) carry no address to match, so they are placed by
// completing the BST post-order when that completion is unique; otherwise
// they keep declaration order in the remaining slots.
inline void poly_gfortran_order_parent(const poly_type* parent,
                                       std::vector<const char*>& names,
                                       std::vector<const void*>& addrs) {
    const size_t n = names.size();
    if (parent == nullptr || parent->native_vtab == nullptr || n == 0)
        return;
    const void* const* pslots = reinterpret_cast<const void* const*>(
        static_cast<const unsigned char*>(parent->native_vtab)
        + sizeof(poly_gfortran_vtab));
    std::vector<int> slot_src(n, -1);   // slot -> original binding index
    std::vector<char> used(n, 0);
    for (size_t s = 0; s < n; ++s) {
        const void* p = pslots[s];
        if (p == nullptr) continue;
        for (size_t k = 0; k < n; ++k) {
            if (used[k] || addrs[k] == nullptr || addrs[k] != p) continue;
            slot_src[s] = static_cast<int>(k);
            used[k] = 1;
            break;
        }
    }
    std::vector<size_t> free_keys;
    for (size_t k = 0; k < n; ++k) {
        if (!used[k]) free_keys.push_back(k);
    }
    bool placed = free_keys.empty();
    if (!placed) {
        std::vector<size_t> ord(n);
        for (size_t i = 0; i < n; ++i) ord[i] = i;
        std::sort(ord.begin(), ord.end(), [&](size_t a, size_t b) {
            return std::strcmp(names[a], names[b]) < 0;
        });
        std::vector<int> fixed(n, -1);
        std::vector<int> slot_key(n, -1);
        for (size_t s = 0; s < n; ++s) {
            if (slot_src[s] < 0) continue;
            const size_t orig = static_cast<size_t>(slot_src[s]);
            for (size_t q = 0; q < n; ++q) {
                if (ord[q] != orig) continue;
                fixed[q] = static_cast<int>(s);
                slot_key[s] = static_cast<int>(q);
                break;
            }
        }
        poly_vtab_postorder solver;
        solver.n = static_cast<int>(n);
        solver.fixed = fixed.data();
        solver.slot_key = slot_key.data();
        std::vector<std::vector<int>> sols;
        const int nsol = solver.solve(0, static_cast<int>(n), 0, sols);
        if (nsol == 1 && sols.size() == 1) {
            std::vector<int> new_src(n, -1);
            bool ok = true;
            for (size_t q = 0; q < n; ++q) {
                const int s = sols[0][q];
                if (s < 0 || static_cast<size_t>(s) >= n
                        || new_src[static_cast<size_t>(s)] >= 0) {
                    ok = false;
                    break;
                }
                new_src[static_cast<size_t>(s)] =
                    static_cast<int>(ord[q]);
            }
            for (size_t s = 0; ok && s < n; ++s) {
                if (slot_src[s] >= 0 && new_src[s] != slot_src[s])
                    ok = false;
            }
            if (ok) {
                slot_src.swap(new_src);
                placed = true;
            }
        }
    }
    if (!placed) {
        size_t j = 0;
        for (size_t s = 0; s < n; ++s) {
            if (slot_src[s] < 0) {
                slot_src[s] = static_cast<int>(free_keys[j++]);
            }
        }
    }
    std::vector<const char*> onames(n, nullptr);
    std::vector<const void*> oaddrs(n, nullptr);
    for (size_t s = 0; s < n; ++s) {
        const int k = slot_src[s];
        if (k < 0) return;
        onames[s] = names[static_cast<size_t>(k)];
        oaddrs[s] = addrs[static_cast<size_t>(k)];
    }
    names.swap(onames);
    addrs.swap(oaddrs);
}

// Wire layout of a gfortran array descriptor header passed to ``_final``.
struct poly_gfortran_array_dim {
    ptrdiff_t stride;
    ptrdiff_t lbound;
    ptrdiff_t ubound;
};
static_assert(sizeof(poly_gfortran_array_dim) == 24,
              "gfortran array descriptor dimension is three ptrdiff_t words");

struct poly_gfortran_array_hdr {
    void* data;
    ptrdiff_t offset;
    struct {
        size_t elem_len;
        int32_t version;
        signed char rank;
        signed char type;
        signed short attribute;
    } dtype;
    ptrdiff_t span;
};
static_assert(sizeof(poly_gfortran_array_hdr) == 40,
              "gfortran array descriptor header is 40 bytes on LP64");

// gfortran ``_copy(src, dst)`` callback for a synthesized vtable.
// Native gfortran allocates raw uninitialized storage via malloc and passes
// ``src`` and ``dst`` here for ``allocate(copy, source=src)``,
// ``allocate(T :: x)``, and polymorphic assignment.  Placement
// default-constructing ``T`` and invoking ``operator=`` matches
// ``scalar_value_new``: allocatable descriptor components (whose copy
// constructor is a shallow bitwise copy) are deep-copied via
// ``assign_component`` instead of sharing heap storage with ``src``.
template<typename T>
inline void poly_gfortran_copy(const void* src, void* dst) {
    if (src == nullptr || dst == nullptr || src == dst) return;
    const T* s = static_cast<const T*>(src);
    if constexpr (std::is_default_constructible_v<T>
                  && std::is_copy_assignable_v<T>) {
        T* d = ::new (dst) T();
        *d = *s;
    } else if constexpr (std::is_copy_constructible_v<T>) {
        ::new (dst) T(*s);
    }
}

template<typename T>
inline const void* poly_gfortran_copy_ptr() {
    if constexpr ((std::is_default_constructible_v<T>
                   && std::is_copy_assignable_v<T>)
                  || std::is_copy_constructible_v<T>) {
        return reinterpret_cast<const void*>(&poly_gfortran_copy<T>);
    } else {
        return nullptr;
    }
}

// gfortran ``_final(array, byte_stride, fini_coarray)`` callback for a
// synthesized vtable.  Runs any declared FINAL hook(s) and resets non-trivial
// objects (via ``poly_reset_scalar``, which invokes ``assign_component({})``
// to release allocatable descriptor components before native gfortran frees
// the outer block).
template<typename T>
inline int32_t poly_gfortran_final(void* raw_desc, int64_t byte_stride,
                                   int8_t /*fini_coarray*/) {
    if (raw_desc == nullptr) return 0;
    const auto* desc = static_cast<const poly_gfortran_array_hdr*>(raw_desc);
    if (desc->data == nullptr) return 0;
    constexpr bool do_reset = !std::is_trivially_copy_assignable_v<T>
                              && std::is_default_constructible_v<T>
                              && std::is_copy_assignable_v<T>;
    const int rank = static_cast<int>(desc->dtype.rank);
    const size_t step = byte_stride > 0
        ? static_cast<size_t>(byte_stride)
        : sizeof(T);
    if (rank <= 0) {
        if constexpr (poly_final<T>::has) {
            poly_final<T>::scalar(desc->data);
        }
        if constexpr (do_reset) {
            poly_reset_scalar<T>(desc->data);
        }
        return 0;
    }
    if (rank > 15) return 0;
    const auto* dims = reinterpret_cast<const poly_gfortran_array_dim*>(
        static_cast<const unsigned char*>(raw_desc)
        + sizeof(poly_gfortran_array_hdr));
    ptrdiff_t extents[15]{};
    ptrdiff_t lbs[15]{};
    ptrdiff_t strides[15]{};
    size_t total = 1;
    for (int k = 0; k < rank; ++k) {
        const ptrdiff_t lb = dims[k].lbound;
        const ptrdiff_t ub = dims[k].ubound;
        const ptrdiff_t ext = ub >= lb ? (ub - lb + 1) : 0;
        if (ext == 0) return 0;
        extents[k] = ext;
        lbs[k] = lb;
        strides[k] = dims[k].stride;
        total *= static_cast<size_t>(ext);
    }
    bool ran_array_final = false;
    if constexpr (poly_final<T>::has_array) {
        ran_array_final = poly_final<T>::array(
            desc->data, extents, lbs, rank, step);
    }
    if (!ran_array_final || do_reset) {
        auto* base = static_cast<unsigned char*>(desc->data);
        for (size_t idx = 0; idx < total; ++idx) {
            size_t rem = idx;
            ptrdiff_t elem_off = 0;
            for (int k = 0; k < rank; ++k) {
                const size_t coord = rem % static_cast<size_t>(extents[k]);
                rem /= static_cast<size_t>(extents[k]);
                elem_off += static_cast<ptrdiff_t>(coord) * strides[k];
            }
            void* elem = base + elem_off * static_cast<ptrdiff_t>(step);
            if (!ran_array_final) {
                if constexpr (poly_final<T>::has) {
                    poly_final<T>::scalar(elem);
                }
            }
            if constexpr (do_reset) {
                poly_reset_scalar<T>(elem);
            }
        }
    }
    return 0;
}

template<typename T>
inline const void* poly_gfortran_final_ptr() {
    if constexpr (poly_final<T>::has || poly_final<T>::has_array
                  || (!std::is_trivially_copy_assignable_v<T>
                      && std::is_default_constructible_v<T>
                      && std::is_copy_assignable_v<T>)) {
        return reinterpret_cast<const void*>(&poly_gfortran_final<T>);
    } else {
        return nullptr;
    }
}

template<typename T>
inline const void* poly_gfortran_def_init_ptr() {
    if constexpr (std::is_default_constructible_v<T>) {
        // Heap-allocate permanently to match the synthesized vtable's own
        // lifetime and avoid static-destruction ordering issues.
        static const T* const inst = new T();
        return static_cast<const void*>(inst);
    } else {
        static const unsigned char zero[sizeof(T)]{};
        return static_cast<const void*>(zero);
    }
}

// The native compiler's vtable for a derived type that only exists in this
// build's converted code: no native object emits ``__vtab_<mod>_<Type>``
// (the weak extern resolves to null), yet a NATIVE module procedure receiving
// the type as a ``class(parent)`` actual reads the descriptor's second word
// as a gfortran vtable and calls through its binding slots.  Handing it the
// f2c ``poly_type*`` token instead makes it interpret token fields as a
// function pointer and jump into data.  Build the compiler-layout vtable from
// the type's declared bindings: inherited slots first in the order the
// parent's native vtable lays them out (so an overridden binding replaces the
// parent's entry at the same index), then new ones in declaration order, with
// the header a native ``class`` consumer also reads (``_size``, ``_extends``,
// ``_hash``).  A converted-only parent already carries its own synthetic
// vtable in ``native_vtab``, in the same wire layout, so the same ordering
// applies recursively.  ``_def_init`` supplies the default-initialized
// template bytes for native ``allocate(copy, mold=src)``, ``_copy``
// deep-copies ``T`` into raw malloc'd storage, and ``_final`` runs any FINAL
// hook and releases allocatable components so native ``allocate(copy,
// source=src)`` / ``deallocate(copy)`` work without null-pointer crashes or
// leaks; ``_deallocate`` stays null until a native trigger is evidenced.
template<typename T>
inline const void* poly_gfortran_synth_vtab(const poly_type* parent,
                                            const poly_binding* own_bt,
                                            size_t own_nb) {
    std::vector<const char*> names;
    std::vector<const void*> addrs;
    poly_collect_tbps(parent, names, addrs);
    // The reference compiler's recorded slot order is the authority when it is
    // present: it covers the type's full effective binding set (inherited
    // bindings, overrides in place, and own additions — DEFERRED ones
    // included, which the parent's native vtable cannot identify), so every
    // slot is placed where gfortran's own vtable puts it.  Only when it is
    // absent does the parent-vtable matching heuristic run.
    size_t order_n = 0;
    const char* const* order =
        poly_gfortran_binding_order<T>::names(order_n);
    bool ordered = false;
    if (order != nullptr && order_n > 0) {
        std::vector<const char*> full_names = names;
        std::vector<const void*> full_addrs = addrs;
        poly_apply_bindings(own_bt, own_nb, full_names, full_addrs);
        if (order_n == full_names.size()) {
            std::vector<const char*> onames(order_n, nullptr);
            std::vector<const void*> oaddrs(order_n, nullptr);
            std::vector<char> taken(order_n, 0);
            bool ok = true;
            for (size_t s = 0; s < order_n; ++s) {
                bool found = false;
                for (size_t k = 0; k < full_names.size(); ++k) {
                    if (!taken[k] && full_names[k] != nullptr
                            && std::strcmp(full_names[k], order[s]) == 0) {
                        taken[k] = 1;
                        onames[s] = full_names[k];
                        oaddrs[s] = full_addrs[k];
                        found = true;
                        break;
                    }
                }
                if (!found) {
                    ok = false;
                    break;
                }
            }
            if (ok) {
                names.swap(onames);
                addrs.swap(oaddrs);
                ordered = true;
            }
        }
    }
    if (!ordered) {
        poly_gfortran_order_parent(parent, names, addrs);
        poly_apply_bindings(own_bt, own_nb, names, addrs);
    }
    const size_t n = addrs.size();
    unsigned char* mem =
        new unsigned char[sizeof(poly_gfortran_vtab) + n * sizeof(const void*)]();
    poly_gfortran_vtab* vt = reinterpret_cast<poly_gfortran_vtab*>(mem);
    vt->hash = poly_gfortran_type_hash(poly_gfortran_type_name<T>::value());
    vt->pad = 0;
    vt->size = static_cast<uint64_t>(sizeof(T));
    vt->extends = parent != nullptr ? parent->native_vtab : nullptr;
    vt->def_init = poly_gfortran_def_init_ptr<T>();
    vt->copy = poly_gfortran_copy_ptr<T>();
    vt->final = poly_gfortran_final_ptr<T>();
    vt->deallocate = nullptr;
    const void** slots = reinterpret_cast<const void**>(mem + sizeof(poly_gfortran_vtab));
    for (size_t k = 0; k < n; ++k) slots[k] = addrs[k];
    return mem;
}
#endif

// Build a flat immutable open-addressing hash table over *own* bindings plus
// all inherited bindings along *parent*'s EXTENDS chain (child overrides win).
inline const poly_binding_index* poly_build_binding_index(
    const poly_binding* own, size_t own_n, const poly_type* parent) {
    std::vector<poly_binding_slot> entries;
    bool unique_hashes = true;
    auto add_binding = [&](const poly_binding& b) {
        if (b.name == nullptr || b.addr == nullptr) return;
        const size_t len = std::strlen(b.name);
        const uint64_t h = poly_hash_fnv1a(b.name, len);
        for (const auto& e : entries) {
            if (e.hash == h) {
                if (e.len == len
                        && (e.name == b.name || std::memcmp(e.name, b.name, len) == 0)) {
                    return;
                }
                unique_hashes = false;
            }
        }
        entries.push_back({h, b.name, len, b.addr});
    };
    for (size_t k = 0; k < own_n; ++k) add_binding(own[k]);
    for (const poly_type* t = parent; t != nullptr; t = t->extends) {
        for (size_t k = 0; k < t->n_bindings; ++k) add_binding(t->bindings[k]);
    }
    if (entries.empty()) return nullptr;
    size_t cap = 4;
    while (cap < entries.size() * 2) cap <<= 1;
    auto* slots = new poly_binding_slot[cap]();
    const size_t mask = cap - 1;
    for (const auto& e : entries) {
        size_t i = static_cast<size_t>(e.hash) & mask;
        while (slots[i].hash != 0) i = (i + 1) & mask;
        slots[i] = e;
    }
    return new poly_binding_index{slots, mask, unique_hashes};
}

// One token per derived type.  ``extends`` is part of the DECLARATION's
// trait, so every site that tags a value of this type gets the same chain.
template<typename T>
inline const poly_type* poly_tag_derived() {
    size_t nb = 0;
    const poly_binding* bt = poly_bindings<T>::table(nb);
    const poly_type* parent = poly_tag_derived_parent<T>();
    static const poly_binding_index* const bidx =
        poly_build_binding_index(bt, nb, parent);
#ifdef F2C_ABI_IFORT
    const ifort_dyntype_t* dt = poly_ifort_dyntype<T>(parent);
    const void* const* tbl = poly_ifort_tbplist<T>(parent, bt, nb);
    const ifort_info_list_t* il = poly_ifort_infolist<T>();
#else
    static const void* const nv = [&]() -> const void* {
        const void* p = poly_native_vtab<T>::ptr();
        return p != nullptr ? p : poly_gfortran_synth_vtab<T>(parent, bt, nb);
    }();
#endif
    static const poly_type tag = {
        POLY_TAG_MAGIC, poly_derived, 0, sizeof(T),
        parent, nullptr,
        &poly_destroy_scalar<T>, &poly_clone_scalar<T>,
        &poly_destroy_array<T>, &poly_clone_array<T>, &poly_alloc_array<T>,
        &poly_create_scalar<T>,
        bt, nb,
        poly_final_scalar<T>(),
        poly_final_array<T>(),
        &poly_reset_scalar<T>,
#ifdef F2C_ABI_IFORT
        dt, tbl, il,
#else
        nv,
#endif
        bidx,
    };
#ifdef F2C_ABI_IFORT
    static const bool _reg = (poly_register_ifort_dyntype(dt, &tag), true);
#else
    static const bool _reg = (poly_register_native_vtab(nv, &tag), true);
#endif
    (void)_reg;
    return &tag;
}

// Instantiate each given type's token once, so its native compiler vtab or
// dyntype is registered in the process even when no call site in the
// translation unit names that type (needed by a converted SELECT TYPE over
// a native actual whose dynamic type only an imported module declares —
// F2018 11.1.3.3 falls to CLASS DEFAULT instead of an abort).  A generated
// header emits one static instance per translation unit with its own
// identifier, because the type set belongs to that header's declaration.
template<typename... Ts>
struct poly_register_native_types {
    poly_register_native_types() { ((void)poly_tag_derived<Ts>(), ...); }
};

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
struct F2C_MAY_ALIAS class_desc {
    T* data = nullptr;               // the object this descriptor designates
#ifdef F2C_ABI_IFORT
    size_t _ifort_elem_len = 0;      // 0x08: sizeof(T)
    ptrdiff_t _ifort_reserved10 = 0; // 0x10
    ptrdiff_t _ifort_flags = 0;      // 0x18: 0x03 when defined/allocated
    ptrdiff_t _ifort_rank = 0;       // 0x20: 0 (scalar)
    ptrdiff_t _ifort_type = 0;       // 0x28: 0
    const void* _ifort_dyntype = nullptr;   // 0x30: _DYNTYPE_PACK*
    const void* _ifort_tbplist = nullptr;   // 0x38: _TBPLIST_PACK*
    ptrdiff_t _ifort_reserved40[5] = {};    // 0x40..0x60
    const void* _ifort_info_list = nullptr; // 0x68: _INFO_LIST_PACK*
    ptrdiff_t _ifort_reserved70 = 0;        // 0x70
    const poly_type* type_info = nullptr;   // 0x78: f2c poly_type*
#else
    const poly_type* type_info = nullptr;   // 0x08: native _vptr or f2c poly_type*
#endif

    // Resolve the descriptor's dynamic type to an f2c ``poly_type*``.
    // On ifort, ``_ifort_dyntype`` (0x30) is authoritative when present so a
    // native-ifort-built descriptor with uninitialized 0x78 never dereferences
    // garbage.
    const poly_type* resolved_tag() const {
#ifdef F2C_ABI_IFORT
        if (_ifort_dyntype != nullptr) {
            return poly_lookup_ifort_dyntype(_ifort_dyntype);
        }
        return poly_tag_is_ours(type_info) ? type_info : nullptr;
#else
        return resolve_poly_tag(type_info);
#endif
    }

    bool has_foreign_tag() const {
#ifdef F2C_ABI_IFORT
        return _ifort_dyntype != nullptr
            && poly_lookup_ifort_dyntype(_ifort_dyntype) == nullptr;
#else
        return type_info != nullptr && resolve_poly_tag(type_info) == nullptr;
#endif
    }

    void clear_tag() {
#ifdef F2C_ABI_IFORT
        _ifort_elem_len = 0;
        _ifort_flags = 0;
        _ifort_dyntype = nullptr;
        _ifort_tbplist = nullptr;
        _ifort_info_list = nullptr;
#endif
        type_info = nullptr;
    }

    // Populate the descriptor's ABI vptr/vtable/dyntype slots from ``raw_tag``.
    // Callers MUST assign ``data`` BEFORE calling ``set_tag`` so ``_ifort_flags``
    // accurately reflects whether storage is associated/allocated.
    void set_tag(const poly_type* raw_tag) {
        const poly_type* tag = resolve_poly_tag(raw_tag);
        if (tag == nullptr) {
#ifdef F2C_ABI_IFORT
            _ifort_elem_len = sizeof(T);
            _ifort_flags = (data != nullptr) ? 0x03 : 0;
            _ifort_dyntype = nullptr;
            _ifort_tbplist = nullptr;
            _ifort_info_list = nullptr;
            type_info = nullptr;
#else
            type_info = raw_tag;
#endif
            return;
        }
#ifdef F2C_ABI_IFORT
        _ifort_elem_len = tag->size ? tag->size : sizeof(T);
        _ifort_flags = (data != nullptr) ? 0x03 : 0;
        _ifort_dyntype = tag->ifort_dyntype;
        _ifort_tbplist = tag->ifort_tbplist;
        _ifort_info_list = tag->ifort_info_list;
        type_info = tag;
#else
        type_info = tag->native_vtab
            ? static_cast<const poly_type*>(tag->native_vtab)
            : tag;
#endif
    }

    class_desc() = default;
    class_desc(std::nullptr_t) {}
    class_desc(null_ptr_t) {}
    class_desc(T* p) : data(p) { if (p != nullptr) set_tag(tag_of<T>()); }
    class_desc(T* p, const poly_type* tag) : data(p) { set_tag(tag); }

    // ── Association (``p => target``, F2018 10.2.2) ──
    // ``p => target`` where the target is a CONCRETE object: the target's
    // declared type IS the association's dynamic type, and the lowering —
    // the layer that knows that type — states it.  A descriptor-to-descriptor
    // association carries the source's own tag, because a polymorphic
    // target's dynamic type is a run-time fact.
    void bind_ptr(T* p, const poly_type* tag) { data = p; set_tag(tag); }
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
            || is_poly_extends_v<U, T>), int> = 0>
    void bind_ptr(U* p, const poly_type* tag) {
        data = p ? &poly_upcast_ref<T>(*p) : nullptr;
        set_tag(tag);
    }
    void bind_ptr(const class_desc& other) {
        data = other.data;
        const poly_type* rtag = other.resolved_tag();
        if (rtag != nullptr) {
            set_tag(rtag);
        } else {
#ifdef F2C_ABI_IFORT
            _ifort_elem_len = other._ifort_elem_len;
            _ifort_flags = other._ifort_flags;
            _ifort_dyntype = other._ifort_dyntype;
            _ifort_tbplist = other._ifort_tbplist;
            _ifort_info_list = other._ifort_info_list;
#endif
            type_info = other.type_info;
        }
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
        || is_poly_extends_v<U, T>, int> = 0>
    void bind_ptr(const f2c::scalar_ptr<U>& p, const poly_type* tag) {
        // The SAME conversion ``operator=(U*)`` uses — the pointee IS the
        // target object, and an ``EXTENDS`` child reaches its parent
        // through the struct's own converting operator.
        U* _u = const_cast<U*>(p.data());
        data = _u ? &poly_upcast_ref<T>(*_u) : nullptr;
        set_tag(tag);
    }

    class_desc& operator=(T* p) {
        data = p;
        if (p != nullptr) set_tag(tag_of<T>());
        else clear_tag();
        return *this;
    }
    class_desc& operator=(std::nullptr_t) {
        data = nullptr; clear_tag(); return *this;
    }
    class_desc& operator=(null_ptr_t) {
        data = nullptr; clear_tag(); return *this;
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
            || is_poly_extends_v<U, T>), int> = 0>
    class_desc& operator=(const U& v) {
        assign_value(v, poly_tag_derived<U>());
        return *this;
    }

    template<typename U, std::enable_if_t<
        !std::is_same_v<U, T>
        && (std::is_base_of_v<T, U>
            || is_poly_extends_v<U, T>), int> = 0>
    class_desc& operator=(const class_desc<U>& rhs) {
        if (rhs.data == nullptr) {
            deallocate();
            return *this;
        }
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) {
            self_tag->destroy(data, 1);
        } else {
            scalar_delete<T>(data);
        }
        data = nullptr;
        const poly_type* rtag = rhs.resolved_tag();
        const poly_type* tag = rtag ? rtag : poly_tag_derived<U>();
        if (tag != nullptr && tag->clone != nullptr) {
            data = static_cast<T*>(tag->clone(rhs.data, 1));
            set_tag(tag);
        } else {
            data = reinterpret_cast<T*>(scalar_value_new<U>(*rhs.data));
            set_tag(poly_tag_derived<U>());
        }
        return *this;
    }

    void assign_from(const class_desc& rhs) {
        if (rhs.data == nullptr) {
            deallocate();
            return;
        }
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) {
            self_tag->destroy(data, 1);
        } else {
            scalar_delete<T>(data);
        }
        data = nullptr;
        const poly_type* rtag = rhs.resolved_tag();
        if (rtag != nullptr && rtag->clone != nullptr) {
            data = static_cast<T*>(rtag->clone(rhs.data, 1));
            set_tag(rtag);
        } else {
            // No tag on the source: the value's DECLARED type is the only
            // type this descriptor knows, and a copy of exactly that type is
            // the declared-type answer.
            data = scalar_value_new<T>(*rhs.data);
            set_tag(tag_of<T>());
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
        static_assert(std::is_convertible_v<U&, T&> || is_poly_extends_v<U, T>,
                      "only the descriptor's declared type or an extension of "
                      "it can be stored into it");
        U* fresh = scalar_value_new<U>(v);
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) self_tag->destroy(data, 1);
        else scalar_delete<T>(data);
        data = reinterpret_cast<T*>(fresh);
        if (tag != nullptr) set_tag(tag);
        else set_tag(tag_of<U>());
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
        T* fresh = scalar_new<T>();
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) self_tag->destroy(data, 1);
        else scalar_delete<T>(data);
        data = fresh;
        set_tag(tag_of<T>());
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
        data = scalar_new<T>();
        set_tag(tag_of<T>());
        return 0;
    }

    // ALLOCATE(t :: x) — the type-spec IS the dynamic type (F2018 9.7.1.2
    // p4), and the allocated object may be LARGER than the declared type.
    // The storage therefore comes from the tag's own ``create`` (the same
    // table the ``class(*)`` descriptor allocates through), and the object
    // is reached as a ``T`` because every extension starts with its parent.
    int resize_as(const poly_type* raw_tag) {
        const poly_type* tag = resolve_poly_tag(raw_tag);
        if (tag == nullptr || tag->create == nullptr) return resize();
        T* fresh = static_cast<T*>(tag->create());
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) self_tag->destroy(data, 1);
        else scalar_delete<T>(data);
        data = fresh;
        set_tag(tag);
        return 0;
    }

    // MOLD=: the target takes the operand's DYNAMIC type (F2018 9.7.1.2) and
    // none of its value — a polymorphic operand's dynamic type is a run-time
    // fact its own descriptor states, while a concrete one's is its declared
    // type (verified against gfortran: ``allocate(x, mold=e)`` with
    // ``type(ext) :: e`` selects ``type is (ext)``).
    void mould_from(const class_desc& src) {
        resize_as(src.resolved_tag());
    }
    template<typename U>
    void mould_from(const U&, const poly_type* tag) {
        resize_as(tag);
    }

    int deallocate() {
        const bool was = (data != nullptr);
        const poly_type* self_tag = resolved_tag();
        if (data != nullptr && self_tag != nullptr) self_tag->destroy(data, 1);
        else scalar_delete<T>(data);
        data = nullptr;
        clear_tag();
        return was ? 0 : 1;
    }

    void nullify() { data = nullptr; clear_tag(); }
};

#ifdef F2C_ABI_IFORT
static_assert(sizeof(class_desc<int>) == 128,
              "ifort class(T) descriptor must be 128 bytes");
static_assert(offsetof(class_desc<int>, _ifort_dyntype) == 0x30,
              "ifort class(T) _dyntype offset must be 0x30");
static_assert(offsetof(class_desc<int>, _ifort_tbplist) == 0x38,
              "ifort class(T) _tbplist offset must be 0x38");
static_assert(offsetof(class_desc<int>, _ifort_info_list) == 0x68,
              "ifort class(T) _info_list offset must be 0x68");
#else
static_assert(sizeof(class_desc<int>) == 16,
              "gfortran class(T) descriptor must be 16 bytes");
#endif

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
    return class_desc<T>(&obj, tag_of<T>());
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
// Layout-compatible with the target compiler's ``class(*)`` descriptor:
//   * gfortran: 24 bytes ``{data, type, len}``, the three-word descriptor
//     gfortran defines for ``class(*)`` (matching ``class_desc<T>``'s
//     16-byte ``{data, type_info}`` prefix).  No extra state lives in the
//     struct: a ``class(*)`` component of a derived type sits at the offset
//     gfortran's record layout assigns every component after it (measured:
//     ``type :: c; class(*), allocatable :: raw; real(8), allocatable ::
//     qvec(:); end type`` puts ``qvec`` at offset 24).
//   * ifort: 128 bytes matching ``class_desc<T>`` and native ifort
//     ``class(*)`` (``data`` at ``0x00``, ``len``/``_ifort_elem_len`` at
//     ``0x08``, ``_ifort_flags`` at ``0x18``, ``_ifort_dyntype`` at ``0x30``,
//     ``_ifort_tbplist`` at ``0x38``, ``_ifort_info_list`` at ``0x68``,
//     reserved bytes at ``0x70``, and f2c ``type`` at ``0x78``).
//
// It owns nothing implicitly: the same object is also the storage of an
// ALLOCATABLE or the association of a POINTER, and ``deallocate`` is the
// operation that releases data — the ``scalar_ptr`` lifetime convention
// this runtime already uses.
struct poly {
    void* data = nullptr;                   // 0x00
#ifdef F2C_ABI_IFORT
    size_t len = 0;                         // 0x08: _ifort_elem_len (CHARACTER length / elem size)
    ptrdiff_t _ifort_reserved10 = 0;        // 0x10
    ptrdiff_t _ifort_flags = 0;             // 0x18: 0x03 (derived) / 0x1003 (intrinsic)
    ptrdiff_t _ifort_rank = 0;              // 0x20: 0 (scalar)
    ptrdiff_t _ifort_type = 0;              // 0x28: 0
    const void* _ifort_dyntype = nullptr;   // 0x30: _DYNTYPE_PACK*
    const void* _ifort_tbplist = nullptr;   // 0x38: _TBPLIST_PACK*
    ptrdiff_t _ifort_reserved40[5] = {};    // 0x40..0x60
    const void* _ifort_info_list = nullptr; // 0x68: _INFO_LIST_PACK*
    unsigned char _ifort_reserved70[8] = {}; // 0x70..0x77
    const poly_type* type = nullptr;        // 0x78: f2c poly_type* (matches class_desc::type_info)
#else
    const poly_type* type = nullptr;        // 0x08: native _vptr or f2c poly_type*
    size_t len = 0;                         // 0x10: CHARACTER length of the dynamic value
#endif

    poly() = default;
    // ``class(*), pointer :: p => NULL()`` — the DISASSOCIATED state, which
    // is a state of this descriptor (no value, no tag).  Spelled as a
    // constructor so a declaration's initializer keeps the one
    // ``null_ptr()`` form every pointer declaration uses.
    poly(null_ptr_t) {}
    poly(std::nullptr_t) {}

    const poly_type* resolved_tag() const {
#ifdef F2C_ABI_IFORT
        if (_ifort_dyntype != nullptr) {
            return poly_lookup_ifort_dyntype(_ifort_dyntype);
        }
        return poly_tag_is_ours(type) ? type : nullptr;
#else
        return resolve_poly_tag(type);
#endif
    }

    bool has_foreign_tag() const {
#ifdef F2C_ABI_IFORT
        return _ifort_dyntype != nullptr
            && poly_lookup_ifort_dyntype(_ifort_dyntype) == nullptr;
#else
        return type != nullptr && resolve_poly_tag(type) == nullptr;
#endif
    }

    size_t char_len() const {
        const poly_type* tag = resolved_tag();
        return (tag && tag->category == poly_character) ? len : 0;
    }

    void clear_tag() {
#ifdef F2C_ABI_IFORT
        _ifort_flags = 0;
        _ifort_dyntype = nullptr;
        _ifort_tbplist = nullptr;
        _ifort_info_list = nullptr;
#endif
        type = nullptr;
        len = 0;
    }

    void set_tag(const poly_type* raw_tag, size_t clen = 0) {
        const poly_type* tag = resolve_poly_tag(raw_tag);
        if (tag == nullptr) {
#ifdef F2C_ABI_IFORT
            len = clen;
            _ifort_flags = 0;
            _ifort_dyntype = nullptr;
            _ifort_tbplist = nullptr;
            _ifort_info_list = nullptr;
            type = nullptr;
#else
            type = raw_tag;
            len = clen;
#endif
            return;
        }
#ifdef F2C_ABI_IFORT
        len = (tag->category == poly_character) ? clen : tag->size;
        _ifort_flags = (data != nullptr)
            ? (tag->category == poly_derived ? 0x03 : 0x1003)
            : 0;
        _ifort_dyntype = tag->ifort_dyntype;
        _ifort_tbplist = tag->ifort_tbplist;
        _ifort_info_list = tag->ifort_info_list;
        type = tag;
#else
        type = tag->native_vtab
            ? static_cast<const poly_type*>(tag->native_vtab)
            : tag;
        len = (tag->category == poly_character) ? clen : 0;
#endif
    }

    // The number of storage units this value's ``destroy``/``clone`` take.
    size_t stretch() const {
        const poly_type* tag = resolved_tag();
        return (tag && tag->category == poly_character) ? len : 1;
    }

    bool is_associated() const noexcept { return data != nullptr; }

    // Fortran NULLIFY(p) / p => NULL(): disassociate without freeing storage.
    void nullify() { data = nullptr; clear_tag(); }

    void deallocate() {
        const poly_type* tag = resolved_tag();
        if (data != nullptr && tag != nullptr) {
            tag->destroy(data, stretch());
        }
        data = nullptr;
        clear_tag();
    }

    // ALLOCATE(type-spec :: x) — the type-spec IS the dynamic type
    // (F2018 9.7.1.2 p4).  Allocate fresh storage through the tag's own
    // ``create`` callback before releasing any previous allocation.
    int resize_as(const poly_type* raw_tag) {
        const poly_type* tag = resolve_poly_tag(raw_tag);
        if (tag == nullptr || tag->create == nullptr) return 1;
        void* fresh = tag->create();
        if (fresh == nullptr) return 1;
        const poly_type* old_tag = resolved_tag();
        if (data != nullptr && old_tag != nullptr) {
            old_tag->destroy(data, stretch());
        }
        data = fresh;
        set_tag(tag);
        return 0;
    }

    // Pointer association (``p => target``): shares the target, deallocates
    // nothing.  The tag is the target's own type, which is what the
    // association's dynamic type is (F2018 10.2.2).
    void bind_ptr(void* target, const poly_type* tag, size_t n = 0) {
        data = target;
        set_tag(tag, n);
    }

    // ``p => q`` between two polymorphic objects: SHARE q's value (and its
    // tag), copy nothing (F2018 10.2.2).
    void bind_from(const poly& src) {
        data = src.data;
        const poly_type* rtag = src.resolved_tag();
        if (rtag != nullptr) {
            set_tag(rtag, rtag->category == poly_character ? src.len : 0);
        } else {
#ifdef F2C_ABI_IFORT
            len = src.len;
            _ifort_flags = src._ifort_flags;
            _ifort_dyntype = src._ifort_dyntype;
            _ifort_tbplist = src._ifort_tbplist;
            _ifort_info_list = src._ifort_info_list;
#else
            len = 0;
#endif
            type = src.type;
        }
    }

    // A non-owning view of one element of a polymorphic array.
    void bind_elem(void* target, const poly_type* tag, size_t n) {
        bind_ptr(target, tag, n);
    }

    poly(const poly&) = default;
    poly(poly&&) = default;

    // Intrinsic assignment from another polymorphic value: a DEEP copy —
    // ``b = a`` copies the value, never the association.
    poly& operator=(const poly& rhs) {
        if (this != &rhs) assign_poly(rhs);
        return *this;
    }
    poly& operator=(std::nullptr_t) {
        data = nullptr;
        clear_tag();
        return *this;
    }
    poly& operator=(null_ptr_t) {
        data = nullptr;
        clear_tag();
        return *this;
    }

    template<typename U>
    poly& operator=(const class_desc<U>& rhs) {
        const poly_type* rtag = rhs.resolved_tag();
        if (rhs.data && rtag) {
            assign_tagged(rhs.data, rtag, 1);
        } else if (rhs.data) {
            assign_tagged(rhs.data, poly_tag_derived<U>(), 1);
        } else {
            deallocate();
        }
        return *this;
    }

    void assign_poly(const poly& rhs) {
        const poly_type* rtag = rhs.resolved_tag();
        if (rhs.data == nullptr || rtag == nullptr) {
            deallocate();
            return;
        }
        assign_tagged(rhs.data, rtag, rhs.stretch());
    }

    // Deep copy of a value whose dynamic type is a RUN-TIME fact held by the
    // caller's descriptor (a ``class(t)`` source reached through a
    // ``class(*)`` assignment or an ``ALLOCATE(x, SOURCE=y)``).  The clone
    // goes through the tag, so an object whose dynamic type is a DESCENDANT
    // of the tag's declared parent is copied whole rather than sliced — the
    // same operation ``assign_poly`` performs, with the tag supplied by the
    // source descriptor instead of by another ``poly``.
    void assign_tagged(const void* src, const poly_type* raw_tag, size_t n) {
        const poly_type* tag = resolve_poly_tag(raw_tag);
        if (src == nullptr || tag == nullptr || tag->clone == nullptr) {
            deallocate();
            return;
        }
        void* fresh = tag->clone(src, n);
        if (fresh == nullptr) {
            deallocate();
            return;
        }
        const poly_type* old_tag = resolved_tag();
        if (data != nullptr && old_tag != nullptr) {
            old_tag->destroy(data, stretch());
        }
        data = fresh;
        set_tag(tag, tag->category == poly_character ? n : 0);
    }

    // Intrinsic assignment from a CONCRETE value at the authority that knows
    // its dynamic type.  The tag and the CHARACTER length are supplied by
    // the lowering, which reads them off the value's Fortran declaration.
    template<typename T>
    void assign_value(const T& v, const poly_type* tag, size_t n = POLY_LEN_FROM_VALUE) {
        if constexpr (std::is_same_v<std::decay_t<T>, poly>) {
            (void)tag;
            (void)n;
            assign_poly(v);
            return;
        } else {
            using E = typename poly_elem<std::decay_t<T>>::type;
            const poly_type* rtag = resolve_poly_tag(tag);
            const size_t el = (n == POLY_LEN_FROM_VALUE) ? poly_value_len(v) : n;
            void* fresh;
            if constexpr (std::is_same_v<E, char>) {
                // A CHARACTER value's storage is the flat buffer the native
                // descriptor points at (data + len), padded/truncated.
                char* d = new char[el > 0 ? el : 1]();
                const char* sp = poly_char_ptr(v);
                const size_t plen = poly_value_len(v);
                const size_t cp = plen < el ? plen : el;
                if (cp) std::memcpy(d, sp, cp);
                for (size_t k = cp; k < el; ++k) d[k] = ' ';
                fresh = d;
            } else {
                fresh = scalar_new<E>(v);
            }
            const poly_type* old_tag = resolved_tag();
            if (data != nullptr && old_tag != nullptr) {
                old_tag->destroy(data, stretch());
            }
            data = fresh;
            set_tag(rtag ? rtag : tag, el);
        }
    }

    // Assigning from a FINITE polymorphic descriptor (``class_desc<U>``):
    // the value lives at ``v.data`` and its dynamic type is the run-time
    // token ``v.type_info`` (which may be an extension of ``U``), never
    // the descriptor struct itself and never the static declared ``tag``
    // when a dynamic token is already present.
    template<typename U>
    void assign_value(const class_desc<U>& v, const poly_type* tag,
                      size_t n = POLY_LEN_FROM_VALUE) {
        (void)n;
        const poly_type* rtag = v.resolved_tag();
        assign_tagged(v.data,
                      rtag ? rtag : (tag ? tag : tag_of<U>()),
                      1);
    }
};

#ifdef F2C_ABI_IFORT
static_assert(sizeof(poly) == 128, "ifort CLASS(*) descriptor must be 128 bytes");
static_assert(offsetof(poly, data) == offsetof(class_desc<int>, data),
              "ifort poly::data offset must match class_desc::data");
static_assert(offsetof(poly, len) == offsetof(class_desc<int>, _ifort_elem_len),
              "ifort poly::len offset must match class_desc::_ifort_elem_len");
static_assert(offsetof(poly, _ifort_dyntype) == offsetof(class_desc<int>, _ifort_dyntype),
              "ifort poly::_ifort_dyntype offset must match class_desc::_ifort_dyntype");
static_assert(offsetof(poly, _ifort_tbplist) == offsetof(class_desc<int>, _ifort_tbplist),
              "ifort poly::_ifort_tbplist offset must match class_desc::_ifort_tbplist");
static_assert(offsetof(poly, _ifort_info_list) == offsetof(class_desc<int>, _ifort_info_list),
              "ifort poly::_ifort_info_list offset must match class_desc::_ifort_info_list");
static_assert(offsetof(poly, type) == offsetof(class_desc<int>, type_info),
              "ifort poly::type offset must match class_desc::type_info");
#else
static_assert(sizeof(poly) == 24,
              "gfortran CLASS(*) descriptor must be 24 bytes ({data, _vptr, _len})");
static_assert(offsetof(poly, data) == offsetof(class_desc<int>, data),
              "gfortran poly::data offset must match class_desc::data");
static_assert(offsetof(poly, type) == offsetof(class_desc<int>, type_info),
              "gfortran poly::type offset must match class_desc::type_info");
#endif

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
        to.set_tag(from.resolved_tag());
    } else {
        to.data = static_cast<T*>(static_cast<void*>(from.data()));
        to.set_tag(tag);
    }
    if (allocated(from)) from.nullify();
}

template<typename F, typename T>
inline void class_move_alloc_class(F& from, class_desc<T>& to) {
    to.deallocate();
    to.data = static_cast<T*>(static_cast<void*>(from.data));
    to.set_tag(from.resolved_tag());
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
    dst.resize_as(src.resolved_tag());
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
    const poly_type* rtag = v.resolved_tag();
    p.assign_tagged(v.data, rtag ? rtag : tag_of<T>(), 1);
}

// Value of a parenthesized finite-polymorphic expression ``(x)`` (F2018 9.4.2):
// deep-copy through the dynamic type so mutations through the dummy cannot
// alias the enclosed object and an extension's dynamic type is preserved.
template<typename T>
inline class_desc<T> value_of(const class_desc<T>& d) {
    class_desc<T> copy;
    copy.assign_from(d);
    return copy;
}

// Value of a parenthesized unlimited-polymorphic expression ``(x)``.
inline poly value_of(const poly& p) {
    poly copy;
    copy.assign_poly(p);
    return copy;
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
    if constexpr (is_scalar_ptr<std::decay_t<F>>::value
                  && !std::is_same_v<typename poly_elem<std::decay_t<F>>::type, char>) {
        const poly_type* rtag = resolve_poly_tag(tag);
        to.deallocate();
        to.bind_ptr(from.data(), rtag ? rtag : tag, 0);
        from.nullify();
    } else {
        poly_assign(to, from, tag);
        from.deallocate();
    }
}

// MOVE_ALLOC(FROM, TO) where the SOURCE is itself unlimited polymorphic:
// its dynamic type travels in its OWN descriptor, so no token is needed and
// none could be built (the value's type is a run-time fact).  The
// allocation is TRANSFERRED, not copied — TO takes FROM's storage and FROM
// is left deallocated (F2018 16.9.137).
inline void poly_move_alloc(poly& from, poly& to) {
    if (&from == &to) return;
    if (from.data == nullptr || from.resolved_tag() == nullptr) {
        to.deallocate();
        return;
    }
    to.deallocate();
    to.bind_from(from);
    from.data = nullptr;
    from.clear_tag();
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
// Organized into five orthogonal concerns:
//   (1) Read-only traversal (extent / count / element / char length)
//   (2) In-place storage vs materialization
//   (3) Association base pointer
//   (4) Per-dimension and leading element strides
//   (5) Dynamic type tag

// ── (1) Read-only traversal ──
// Whether an array object offers ``to_arr()`` for fallback materialization.
template<typename A, typename = void>
struct poly_has_to_arr : std::false_type {};
template<typename A>
struct poly_has_to_arr<A, std::void_t<decltype(
    std::declval<const A&>().to_arr())>> : std::true_type {};

// Whether an array object exposes 0-based ``flat_elem(int)``.
template<typename A, typename = void>
struct poly_has_flat_elem : std::false_type {};
template<typename A>
struct poly_has_flat_elem<A, std::void_t<decltype(
    std::declval<const A&>().flat_elem(0))>> : std::true_type {};

// A view of a flat CHARACTER buffer (``fstrs_view``) states its element
// length directly; every other array states it through its element type.
template<typename A, typename = void>
struct poly_has_len_fn : std::false_type {};
template<typename A>
struct poly_has_len_fn<A, std::void_t<decltype(
    std::declval<const A&>().len())>> : std::true_type {};

// ── (3) Association base pointer traits ──
// A native-descriptor mirror (``fortran_array``) spells its element pointer
// ``base()`` and its own ``to_arr()`` is a COPY.  Taking the copy would leave
// the view pointing at a temporary that dies with this expression, so the
// pointer accessor is preferred whenever the object has one.
template<typename A, typename = void>
struct poly_has_base : std::false_type {};
template<typename A>
struct poly_has_base<A, std::void_t<decltype(
    std::declval<const A&>().base())>> : std::true_type {};

template<typename A, typename = void> struct poly_has_assoc_base : std::false_type {};
template<typename A> struct poly_has_assoc_base<A, std::void_t<decltype(
    std::declval<const A&>().assoc_base())>> : std::true_type {};
template<typename A, typename = void> struct poly_has_first_elem : std::false_type {};
template<typename A> struct poly_has_first_elem<A, std::void_t<decltype(
    std::declval<const A&>().first_elem())>> : std::true_type {};

// ── (4) Per-dimension and leading element strides ──
// Fortran associates an assumed-shape dummy with the actual's elements
// DIRECTLY (F2018 15.5.2.4 — no copy), and a POINTER may designate a stepped
// SECTION (``p => a(1:10:3)``), so the descriptor the caller builds must
// carry the actual's stride.  ``ptr_array`` and ``part_ref_view`` state
// 0-arg ``elem_stride()``; descriptor slices state ``assoc_step(d)``;
// ``arrs_section`` states 1-based ``section_step(d+1)``; ``fortran_array``
// and ``arr`` state per-dimension ``elem_stride(d)``.
template<typename A, typename = void>
struct poly_has_elem_stride : std::false_type {};
template<typename A>
struct poly_has_elem_stride<A, std::void_t<decltype(
    std::declval<const A&>().elem_stride())>> : std::true_type {};

template<typename A, typename = void>
struct poly_has_dim_stride : std::false_type {};
template<typename A>
struct poly_has_dim_stride<A, std::void_t<decltype(
    std::declval<const A&>().elem_stride(0))>> : std::true_type {};

template<typename A, typename = void> struct poly_has_assoc_step : std::false_type {};
template<typename A> struct poly_has_assoc_step<A, std::void_t<decltype(
    std::declval<const A&>().assoc_step(0))>> : std::true_type {};
template<typename A, typename = void> struct poly_has_section_step : std::false_type {};
template<typename A> struct poly_has_section_step<A, std::void_t<decltype(
    std::declval<const A&>().section_step(1))>> : std::true_type {};

// ── (1) Read-only extent, lbound, and result-rank lookup (via unified array_traits) ──
template<typename A>
inline ptrdiff_t elem_extent_of(const A& a, int d) {
    using D = std::decay_t<A>;
    if constexpr (is_f2c_array_v<D>) {
        return array_traits<D>::extent(a, d);
    } else {
        return static_cast<ptrdiff_t>(a.extent(d));
    }
}

template<typename A>
inline ptrdiff_t elem_lbound_of(const A& a, int d) {
    using D = std::decay_t<A>;
    if constexpr (is_f2c_array_v<D>) {
        return array_traits<D>::lbound(a, d);
    } else {
        return static_cast<ptrdiff_t>(a.lbound(d));
    }
}

template<typename A>
inline int _poly_result_rank(const A& a) {
    using D = std::decay_t<A>;
    if constexpr (is_f2c_array_v<D>) {
        return array_traits<D>::runtime_rank(a);
    } else {
        return static_cast<int>(_f2c_array_rank(a));
    }
}

// ── (4) Stride lookup helpers ──
template<typename A>
inline ptrdiff_t elem_stride_of(const A& a) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_elem_stride<D>::value) {
        return static_cast<ptrdiff_t>(a.elem_stride());
    } else if constexpr (poly_has_assoc_step<D>::value) {
        return a.assoc_step(0);
    } else if constexpr (poly_has_section_step<D>::value) {
        return a.section_step(1);
    } else if constexpr (poly_has_dim_stride<D>::value) {
        if constexpr (poly_has_base<D>::value) {
            if (!a.is_allocated() || a.rank() == 0) return 1;
        }
        const ptrdiff_t st = a.elem_stride(0);
        return st != 0 ? st : 1;
    } else {
        return 1;
    }
}

template<typename A>
inline ptrdiff_t elem_stride_of(const A& a, int d) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_assoc_step<D>::value) {
        return a.assoc_step(d);
    } else if constexpr (poly_has_section_step<D>::value) {
        return a.section_step(d + 1);
    } else if constexpr (poly_has_dim_stride<D>::value) {
        return a.elem_stride(d);
    } else {
        ptrdiff_t run = 1;
        for (int k = 0; k < d; ++k) {
            const ptrdiff_t e = elem_extent_of(a, k);
            if (e <= 0) return 0;
            run *= e;
        }
        return run;
    }
}

// ── (2) In-place storage vs materialization ──
// An object whose storage a view may point at directly: a native descriptor
// mirror (``base()``), a container that states its own association
// (``elem_stride()`` beside ``data()``, e.g. ``ptr_array``/``part_ref_view``),
// or a registered non-section, non-lazy array exposing direct ``data()``
// (``arr``, ``farrs``, ``farrs_view``).  Sections, lazy expressions, and
// ``fstrs_view`` (``has_data == false``) stay out-of-place so a view never
// aliases a temporary or drops strides.
template<typename A>
struct poly_storage_in_place
    : std::integral_constant<bool,
          poly_has_base<std::decay_t<A>>::value
          || poly_has_elem_stride<std::decay_t<A>>::value
          || (is_f2c_has_data_v<std::decay_t<A>>
              && !is_f2c_section_v<std::decay_t<A>>
              && !is_f2c_lazy_expr_v<std::decay_t<A>>)> {};

// ── (3) Association base pointer lookup ──
// The element pointer of *a*, with its ELEMENT TYPE — the typed sibling of
// ``poly_data_of``, for a caller that must hand a ``T*`` to something
// (``fortran_array::from_contiguous`` and its siblings).
//
// Asking the OBJECT removes the choice between ``assoc_base()``,
// ``first_elem()``, ``base()``, and ``data()`` at compile time.
template<typename A>
inline auto elem_ptr_of(A& a) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_assoc_base<D>::value) {
        return a.assoc_base();
    } else if constexpr (poly_has_first_elem<D>::value) {
        return a.first_elem();
    } else if constexpr (poly_has_base<D>::value) {
        return a.base();
    } else {
        return a.data();
    }
}
template<typename A>
inline auto elem_ptr_of(const A& a) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_assoc_base<D>::value) {
        return a.assoc_base();
    } else if constexpr (poly_has_first_elem<D>::value) {
        return a.first_elem();
    } else if constexpr (poly_has_base<D>::value) {
        return a.base();
    } else {
        return a.data();
    }
}

template<typename A>
inline const void* poly_data_of(const A& a) {
    return static_cast<const void*>(elem_ptr_of(a));
}

template<typename A>
inline decltype(auto) poly_arr_of(const A& src) {
    using D = std::decay_t<A>;
    if constexpr (poly_storage_in_place<D>::value) {
        return (src);
    } else if constexpr (poly_has_to_arr<D>::value) {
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
    if constexpr (poly_has_base<std::decay_t<A>>::value) {
        return a.base()[0];
    } else {
        return a.data()[0];
    }
}

// The i-th element of an array object, read through ``flat_elem`` — the ONE
// element accessor every array family here states (``arr``, the sections,
// the native-descriptor mirror, ``ptr_array``, ``poly_array``, the
// whole-array part reference, an implied-DO generator).
template<typename A>
inline decltype(auto) poly_elem_ref(const A& a, size_t i) {
    if constexpr (poly_has_flat_elem<std::decay_t<A>>::value) {
        return a.flat_elem(static_cast<int>(i));
    } else {
        return a.data()[i];
    }
}

// The element COUNT of the object ``poly_arr_of`` returned — read through
// ``array_traits<D>::size`` when registered so ``fstrs_view`` reports element
// count rather than character length.
template<typename A>
inline size_t poly_count_of(const A& a) {
    using D = std::decay_t<A>;
    if constexpr (is_f2c_array_v<D>) {
        return array_traits<D>::size(a);
    } else if constexpr (poly_has_base<D>::value) {
        return static_cast<size_t>(a.size());
    } else {
        return static_cast<size_t>(a.capacity());
    }
}

template<typename A>
inline size_t poly_first_elem_len(const A& a) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_len_fn<D>::value) {
        return a.len();
    } else if constexpr (poly_has_assoc_base<D>::value && poly_has_assoc_step<D>::value) {
        if constexpr (std::is_same_v<typename D::value_type, fstring<0>>) {
            return static_cast<size_t>(a.assoc_elem_span());
        }
    }
    if (poly_count_of(a) == 0) return 0;
    if constexpr (poly_has_assoc_base<D>::value
                  || poly_has_first_elem<D>::value
                  || poly_has_base<D>::value) {
        return poly_value_len(elem_ptr_of(a)[0]);
    } else {
        return poly_value_len(a.data()[0]);
    }
}

// ── (5) Dynamic type ──

// ── The POLYMORPHIC ARRAY descriptor ─────────────────
//
// A polymorphic array's dynamic type is shared by all its elements (F2018
// 7.3.2.2), so ONE tag describes the whole array.  ``_data`` is a dense,
// column-major buffer: ``stride()`` bytes per element, where a CHARACTER
// element is ``len`` characters.  The rank is a STATIC fact from the
// declaration (``template<int N>``); extents and lower bounds are run-time
// values.
//
// ``T`` is the DECLARED element type and is what separates the two
// polymorphic forms — the OBJECT is the same either way, which is why they
// share this one descriptor:
//
//   * ``poly_array<N>`` (``T`` = ``void``) — ``class(*)``: no declared
//     element type at all, so nothing but the tag says what an element is.
//   * ``poly_array<N, t>`` — ``class(t)``: the declared type is known, so an
//     element is a ``class_desc<t>`` (the tag is the ARRAY's, F2018 7.3.2.2,
//     and every element reports it) and the storage is ``t``'s — which is
//     what lets the declared type's components be read, the array be
//     walked as an ``arr<t, N>``, and a monomorphic dummy be bound to it.
//     Only that declared-type surface is conditional on ``T``: the layout,
//     every shape accessor and every tag operation are identical, so a
//     rank-erased ``class(*)`` descriptor still binds either form.
// The DYNAMIC type a value's elements have, as the array descriptor states
// it — what an UNLIMITED polymorphic (``class(*)``) array takes from its
// source (F2018 10.2.1.3 with 7.3.2.2: the allocatable takes expr's bounds,
// and every element of an unlimited polymorphic array is expr's dynamic
// type).
//
// A POLYMORPHIC source states it on its own descriptor, and that is the only
// answer that survives a dynamic type the C++ type does not name (an
// extension stored in a ``class(t)`` array).  Every other array states it
// through its element type, because a value only ever has the type it was
// declared with — the same rule ``class_desc::operator=(const T&)`` follows.
template<typename A, typename = void>
struct poly_states_tag : std::false_type {};
template<typename A>
struct poly_states_tag<A, std::void_t<decltype(
    std::declval<const A&>().type)>> : std::true_type {};

template<typename A>
inline const poly_type* poly_source_tag(const A& src) {
    if constexpr (poly_states_tag<std::decay_t<A>>::value) {
        if (src.type != nullptr) return src.type;
    }
    using E = std::remove_cv_t<std::remove_reference_t<
        decltype(poly_first_ref(poly_arr_of(src)))>>;
    return tag_of<E>();
}

template<int N, typename T = void>
struct F2C_MAY_ALIAS poly_array {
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
    ptrdiff_t _ext[f2c_max_rank] = {};
    ptrdiff_t _lb[f2c_max_rank] = {};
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
    // Per-dimension signed element strides for non-contiguous multi-rank
    // associations (e.g. a(1:2,:) -> strides {1, 4}).  Fixed-size so every
    // rank specialization including rank-erased poly_array<0> shares the
    // exact same member offsets.
    ptrdiff_t _strides[f2c_max_rank] = {};
    bool _has_strides = false;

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

    void _set_strides(const ptrdiff_t* st, int nd) {
        _stride = (nd > 0 && st != nullptr) ? st[0] : 1;
        bool uniform = true;
        ptrdiff_t run = _stride;
        for (int d = 0; d < f2c_max_rank; ++d) {
            if (d < nd && st != nullptr) {
                _strides[d] = st[d];
                if (st[d] != run) uniform = false;
                run *= (_ext[d] > 0 ? _ext[d] : 0);
            } else {
                _strides[d] = 0;
            }
        }
        _has_strides = !uniform;
    }

    void _reset_dense_strides() {
        _stride = 1;
        _has_strides = false;
        for (int d = 0; d < f2c_max_rank; ++d) _strides[d] = 0;
    }

    // IS_CONTIGUOUS's answer for this descriptor, matching native gfortran and
    // ifort stride-product checks (including zero-sized slices).
    bool contiguous() const {
        const int nd = _nd();
        if (nd <= 0) return _stride == 1;
        ptrdiff_t run = 1;
        for (int d = 0; d < nd; ++d) {
            if (elem_stride(d) != run) return false;
            run *= _ext[d];
        }
        return true;
    }
    // The step every element walk below (and the shared element-pointer
    // helper) steps by — one spelling, so a reader and an accessor cannot
    // disagree about the layout.
    ptrdiff_t elem_stride() const { return _stride; }
    ptrdiff_t elem_stride(int d) const {
        if (d < 0 || d >= f2c_max_rank) return 0;
        if (_has_strides) return _strides[d];
        ptrdiff_t run = _stride;
        for (int k = 0; k < d; ++k) {
            if (_ext[k] <= 0) return 0;
            run *= _ext[k];
        }
        return run;
    }

    ptrdiff_t _flat_elem_off(size_t i) const {
        if (!_has_strides) return static_cast<ptrdiff_t>(i) * _stride;
        ptrdiff_t off = 0;
        size_t rem = i;
        const int nd = _nd();
        for (int d = 0; d < nd; ++d) {
            const ptrdiff_t e = _ext[d];
            if (e <= 0) return 0;
            const size_t ue = static_cast<size_t>(e);
            off += static_cast<ptrdiff_t>(rem % ue) * _strides[d];
            rem /= ue;
        }
        return off;
    }

    ptrdiff_t _coord_elem_off(const ptrdiff_t* idx, int want) const {
        ptrdiff_t off = 0;
        const int nd = _nd();
        for (int d = 0; d < nd; ++d) {
            const ptrdiff_t i_d = (d < want && idx != nullptr) ? idx[d] : _lb[d];
            off += (i_d - _lb[d]) * elem_stride(d);
        }
        return off;
    }

    char* _flat_byte_ptr(size_t i) const {
        return static_cast<char*>(_data)
            + _flat_elem_off(i) * static_cast<ptrdiff_t>(stride());
    }

    char* _coord_byte_ptr(const ptrdiff_t* idx, int want) const {
        return static_cast<char*>(_data)
            + _coord_elem_off(idx, want) * static_cast<ptrdiff_t>(stride());
    }

    // The BYTE step from one element to the next — the tag's storage size
    // scaled by the association's own element step.  This is what a
    // descriptor handed to a MONOMORPHIC dummy must record: the callee walks
    // objects of the array's dynamic type, which may be an extension larger
    // than the declared one (F2018 7.3.2.2).
    size_t elem_bytes() const {
        return stride() * static_cast<size_t>(_stride);
    }

    // The SHAPE's element count, independent of whether storage is held.
    // ``capacity()`` answers SIZE, which is 0 for an unallocated object — the
    // right answer for the intrinsic and the WRONG one for an allocation
    // that is sizing the storage it is about to take (``resize`` clears
    // ``_data`` first, so reading ``capacity()`` there asked for 0 bytes and
    // every ``ALLOCATE`` took a one-element buffer; measured:
    // gap_dg_is_contiguous_4's ``ct(10)``, whose later walk wrote past it).
    size_t count_of_shape() const {
        size_t n = 1;
        for (int d = 0; d < _nd(); ++d) n *= static_cast<size_t>(_ext[d]);
        return n;
    }
    size_t capacity() const {           // element count (SIZE)
        if (_data == nullptr) return 0;
        return count_of_shape();
    }
    size_t count() const { return capacity(); }
    // The element count under the name the other containers share
    // (``part_ref``'s shape walk reads ``size()`` from every array family).
    size_t size() const { return capacity(); }
    size_t extent(int d) const { return static_cast<size_t>(_ext[d]); }
    ptrdiff_t lbound(int d) const { return _lb[d]; }
    ptrdiff_t ubound(int d) const { return _lb[d] + _ext[d] - 1; }
    // F2018 10.2.2.3 (bounds-remapping-list): replace the shape the binding
    // took from the target with the POINTER's own bounds.  One lower:upper
    // pair per dimension; target elements beyond the remapped size are not
    // associated (their storage stays the target's, which still owns it).
    void remap_bounds(std::initializer_list<int> lbs,
                      std::initializer_list<int> ubs) {
        const int r = _nd();
        auto li = lbs.begin();
        auto ui = ubs.begin();
        for (int k = 0; k < r; ++k) {
            const ptrdiff_t lo = li != lbs.end() ? *li++ : 1;
            const ptrdiff_t hi = ui != ubs.end() ? *ui++ : lo - 1;
            _lb[k] = lo;
            _ext[k] = hi >= lo ? (hi - lo + 1) : 0;
        }
        has_lower = true;
    }

    // The STRIDE of one element in the buffer: a CHARACTER element is
    // ``len`` characters, everything else is one storage element.
    size_t stride() const {
        return (type && type->category == poly_character)
                   ? len : (type ? type->size : 0);
    }

    // The buffer's size in BYTES — what the allocation hooks take.  It is
    // the SHAPE's size, not SIZE(): an allocation is asked for the storage it
    // is about to take, before any is held.
    size_t bytes() const { return count_of_shape() * stride(); }

    // The STORAGE DISCIPLINE of this descriptor's buffer.  A rank-0
    // descriptor designates ONE scalar value (``poly_scalar_assoc`` /
    // ``poly_class_assoc`` / ``make_poly_scalar`` — an assumed-rank dummy
    // bound to a scalar actual), and its storage is the tag's SCALAR
    // storage (``create``/``clone``/``destroy``), which matches the ABI's
    // scalar allocator.  Every other descriptor holds the tag's ARRAY
    // storage (``alloc_array``/``clone_array``/``destroy_array``).  Mixing
    // the two hands an ifort aligned scalar block to ``delete[]`` (measured:
    // gap_dg_intent_out_19's ``_f2c_arg_1_ar.deallocate()`` after
    // ``poly_scalar_assoc`` aborted with "double free or corruption").  The
    // rank read is the object's own, so the rank-erased form answers it the
    // same way every other walk here does.
    bool _scalar_storage() const { return rank() == 0; }
    size_t _scalar_units() const {
        return (type != nullptr && type->category == poly_character)
                   ? len : static_cast<size_t>(1);
    }
    size_t _array_units() const {
        return (type != nullptr && type->category == poly_character)
                   ? (count_of_shape() * len) : count_of_shape();
    }
    void _destroy_storage() {
        if (_data == nullptr || type == nullptr) return;
        if (_scalar_storage()) {
            type->destroy(_data, _scalar_units());
        } else {
            type->destroy_array(_data);
        }
    }
    void* _clone_storage() const {
        if (_data == nullptr || type == nullptr) return nullptr;
        if (_scalar_storage()) {
            return type->clone ? type->clone(_data, _scalar_units())
                               : nullptr;
        }
        const int nd = _nd();
        ptrdiff_t st[f2c_max_rank] = {};
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            st[d] = elem_stride(d);
        }
        return type->clone_array(_data, count_of_shape(), len, _ext, st, nd);
    }
    void* _alloc_storage() const {
        if (type == nullptr) return nullptr;
        if (_scalar_storage()) {
            if (type->category == poly_character) {
                const size_t n = len > 0 ? len : 1;
                return new char[n]();
            }
            return type->create();
        }
        return type->alloc_array(_array_units());
    }

    // FINALIZE every element by its DYNAMIC type (F2018 7.5.6.2(1)).
    //
    // The sequence is decided by each element's dynamic type, which the
    // descriptor carries as its token.  The token's ``finalize_scalar`` hook
    // is the type's WHOLE chain — its own finals and then its parent
    // component's (F2018 7.5.6.2(2)) — so this walk needs no type from the
    // call site, and in particular never the DECLARED element type, which is
    // the one thing the dynamic type may refine away.
    //
    // The element stride is the DESCRIPTOR's (``stride() * _stride``), the
    // same walk ``flat_elem`` performs, so a strided association finalizes
    // the elements it designates and no others.
    bool finalize_by_tag() {
        if (!owns) return false;
        return finalize_elements();
    }

    bool finalize_elements() {
        const poly_type* tag = type;   // the OBJECT's dynamic type
        if (_data == nullptr || tag == nullptr
                || tag->category != poly_derived) {
            return false;
        }
        // RANK FIRST (F2018 7.5.6.2(1)(1)): "If the dynamic type of the
        // entity has a final subroutine whose dummy argument has the same
        // kind type parameters and rank as the entity being finalized, it is
        // called ... Otherwise, if there is an elemental final subroutine ...,
        // it is called".  An array entity therefore takes its type's rank-N
        // final when it has one, and only falls back to the per-element walk
        // when it does not.  Running the element walk first fired a SCALAR
        // final once per element where the declared-type sequence would have
        // called the rank-1 one once (measured: gap_dg_finalize_38's
        // ``deallocate (MyClassArray)``, whose ``destructor2`` never ran and
        // ``destructor1`` ran twice, so ``final_count`` read 2 where the case
        // expects 1 — STOP 141).
        //
        // A strided association is NOT offered to the whole-array final: it
        // takes a contiguous descriptor, and handing it base/extents while
        // the elements sit a step apart would finalize the gaps.
        // The BYTE step between elements: the tag's own storage size, scaled
        // by the association's step.  The hook hands it to the PARENT chain
        // unchanged, so a parent component's descriptor walk steps through
        // the extension's objects rather than through its own size.
        const size_t st = stride();
        if (tag->finalize_array != nullptr && contiguous()) {
            const int nd = _nd();
            ptrdiff_t ext[f2c_max_rank] = {};
            ptrdiff_t lbs[f2c_max_rank] = {};
            for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
                ext[d] = _ext[d];
                lbs[d] = _lb[d];
            }
            if (tag->finalize_array(_data, ext, lbs, nd, st)) return true;
        }
        if (tag->finalize_scalar == nullptr) return false;
        const size_t n = count_of_shape();
        for (size_t i = 0; i < n; ++i)
            tag->finalize_scalar(_flat_byte_ptr(i));
        return true;
    }

    void reset_elements() {
        const poly_type* tag = type;
        if (tag == nullptr) {
            if constexpr (!std::is_void_v<T>) {
                tag = tag_of<T>();
            }
        }
        if (_data == nullptr || tag == nullptr || tag->reset == nullptr) return;
        const size_t n = count_of_shape();
        for (size_t i = 0; i < n; ++i)
            tag->reset(_flat_byte_ptr(i));
    }

    bool is_associated() const noexcept { return _data != nullptr; }

    // Fortran NULLIFY(p) / p => NULL(): disassociate without freeing storage.
    void nullify() {
        _data = nullptr;
        type = nullptr;
        len = 0;
        owns = false;
        _reset_dense_strides();
        for (int d = 0; d < _nd(); ++d) { _ext[d] = 0; _lb[d] = 1; }
        has_lower = false;
    }

    void deallocate() {
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        _data = nullptr;
        type = nullptr;
        len = 0;
        _reset_dense_strides();
        for (int d = 0; d < _nd(); ++d) { _ext[d] = 0; _lb[d] = 1; }
        has_lower = false;
    }

    // ALLOCATE(x(dims)): the dynamic type is unchanged (an untyped ALLOCATE
    // of class(*) requires MOLD/SOURCE, which is the assign_from path).
    //
    // TWO spellings of the same statement, because the caller decides which
    // it can write: a braced list when the EXTENTS are a compile-time-known
    // group (the lowering emits that for a stated allocate-shape-spec-list),
    // and a variadic list when the statement is written with one argument per
    // dimension.  The variadic form mirrors ``fortran_array::resize`` — the
    // monomorphic descriptor spells the identical statement with positional
    // extents, so a polymorphic one that accepted only the braced form made
    // the SAME Fortran compile under one declaration and not the other
    // (measured: gap_dg_select_rank_1's ``allocate(x(1,1))`` inside a
    // ``class(mytype), allocatable, dimension(..)`` dummy's ``rank (2)``
    // branch — "no matching function for call to
    // 'poly_array<0, mytype>::resize(int, int)'").
    //
    // The rank-erased form (``N == 0``) has no template rank to bound the
    // list, so its bound is the standard's maximum rank, exactly as
    // ``fortran_array``'s does: the CALLER's descriptor states the rank the
    // statement must match (F2018 9.7.1.2).
    template<typename... D,
             std::enable_if_t<(sizeof...(D) >= 1)
                 && (sizeof...(D) <= (N > 0 ? N : f2c_max_rank))
                 && (std::is_convertible_v<D, ptrdiff_t> && ...), int> = 0>
    int resize(D... ds) {
        return resize({static_cast<ptrdiff_t>(ds)...});
    }

    int resize(std::initializer_list<ptrdiff_t> dims) {
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        _data = nullptr;
        const int nd = _nd();
        int d = 0;
        for (ptrdiff_t e : dims) { if (d < nd) { _ext[d] = e; _lb[d] = 1; } ++d; }
        for (; d < nd; ++d) { _ext[d] = 1; _lb[d] = 1; }
        _reset_dense_strides();
        has_lower = false;
        if (type != nullptr) _data = _alloc_storage();
        return 0;
    }

    // ALLOCATE ON A FINITE POLYMORPHIC ARRAY (``class(t) :: v(:)``).
    //
    // The statement STATES the object's dynamic type (F2018 9.7.2.1: the
    // type-spec's when one is given, the declared type otherwise), and the
    // storage must be of THAT type — an extension is larger than the
    // declared one — so the tag and the extents are written in ONE call.
    // Emitting them as two statements is how one of the two gets forgotten:
    // ``allocate(rec2 :: v(3))`` used to emit the bare ``resize({3})``, so
    // the descriptor allocated nothing and kept no tag, and every SELECT TYPE
    // guard over it took the CLASS DEFAULT branch.
    //
    // The declared tag is supplied by the lowering (the layer that knows the
    // Fortran declaration), exactly as ``assign_from`` receives it.
    int resize_as(const poly_type* t, std::initializer_list<ptrdiff_t> dims) {
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        _data = nullptr;
        type = resolve_poly_tag(t);
        len = 0;
        return resize(dims);
    }

    void set_lbound(int d, ptrdiff_t v) {
        if (d >= 0 && d < _nd()) { _lb[d] = v; has_lower = true; }
    }

    void set_type(const poly_type* t, size_t n = 0) { type = resolve_poly_tag(t); len = n; }

    // Intrinsic assignment / ALLOCATE(..., SOURCE=) from the SAME
    // polymorphic shape: deep copy; tag and shape follow the source.
    template<typename U>
    void assign_poly(const poly_array<N, U>& rhs) {
        if (reinterpret_cast<const void*>(this) == reinterpret_cast<const void*>(&rhs)) return;
        if (rhs._data == nullptr || rhs.type == nullptr) {
            deallocate();
            return;
        }
        void* fresh = rhs._clone_storage();
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        _data = fresh;
        type = rhs.type;
        len = rhs.len;
        // ``_clone_storage`` always materializes a dense buffer.
        _reset_dense_strides();
        if constexpr (N == 0) _rank = rhs._rank;
        for (int d = 0; d < _nd(); ++d) {
            _ext[d] = rhs._ext[d];
            _lb[d] = rhs._lb[d];
        }
        has_lower = rhs.has_lower;
        owns = true;
    }

    poly_array clone() const {
        poly_array r;
        r.assign_poly(*this);
        return r;
    }

    poly_array() = default;
    poly_array(const poly_array&) = default;
    poly_array(poly_array&&) = default;

    poly_array& operator=(const poly_array& rhs) {
        assign_poly(rhs);
        return *this;
    }
    poly_array& operator=(std::nullptr_t) {
        deallocate();
        return *this;
    }
    poly_array& operator=(null_ptr_t) {
        deallocate();
        return *this;
    }

    // ``p => q`` between two polymorphic ARRAY descriptors: share the
    // storage and its tag, allocate nothing (F2018 10.2.2).
    void bind_from(const poly_array& src) {
        _data = src._data;
        type = src.type;
        len = src.len;
        // The ELEMENT STEP is part of the association: a target may be a
        // STRIDED section (``cp => ct(4::3)``, F2018 9.7.1 R927), and the
        // answer IS_CONTIGUOUS draws from it.  Dropping it made every
        // stepped association answer TRUE (measured:
        // gap_dg_is_contiguous_4's ``cp => ct(4::3)``, STOP 99).
        _stride = src._stride;
        _has_strides = src._has_strides;
        for (int d = 0; d < f2c_max_rank; ++d) {
            _strides[d] = src._strides[d];
        }
        for (int d = 0; d < _nd(); ++d) {
            _ext[d] = src._ext[d];
            _lb[d] = src._lb[d];
        }
        has_lower = src.has_lower;
        owns = false;
    }

    // STORE a source array's elements as ``E`` values, densely: the shape
    // follows the source and the tag is the statement's.  One helper for
    // every intrinsic assignment whose element type the DESCRIPTOR already
    // states (``assign_from`` and ``mould_from``), so the two cannot derive
    // the shape or the storage twice.
    template<typename E, typename Src, typename A>
    void _assign_dense(const Src& src, const A& a, const poly_type* tag) {
        const size_t n = poly_count_of(a);
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        type = tag;
        len = 0;
        _reset_dense_strides();
        const int src_rank = _poly_result_rank(src);
        const int nd = N > 0 ? N : src_rank;
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            const bool from_src = d < src_rank;
            _ext[d] = from_src ? elem_extent_of(src, d) : static_cast<ptrdiff_t>(1);
            _lb[d] = from_src ? elem_lbound_of(src, d) : static_cast<ptrdiff_t>(1);
        }
        if constexpr (N == 0) {
            for (int d = nd; d < f2c_max_rank; ++d) { _ext[d] = 0; _lb[d] = 1; }
        }
        has_lower = true;
        E* d = new E[n > 0 ? n : 1]();
        for (size_t i = 0; i < n; ++i)
            d[i] = static_cast<E>(poly_elem_ref(a, i));
        _data = d;
        owns = true;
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
        if constexpr (!std::is_void_v<T>) {
            // A FINITE polymorphic array stores each element as the value it
            // IS, which for a non-CHARACTER source is the source's element
            // type — and that type IS the descriptor's dynamic type, because
            // a value only ever has the type it was declared with (the same
            // rule ``class_desc::operator=(const T&)`` states, and the one
            // that makes an extension's extra components survive the copy).
            //
            // Storing the DECLARED type ``T`` instead was the defect here:
            // the tag still became the source's (``tag``), so ``stride()``
            // answered the TAG's size while the buffer held ``T``-sized
            // objects, and every walk that goes through the tag —
            // ``flat_elem``, ``to_arr``, ``part_ref`` — addressed
            // ``sizeof(T)`` bytes into a buffer of the dynamic type's
            // elements.  Measured: gap_dg_class_dummy_7's
            // ``A = [(REC2(I, I+1), I = 1, 10)]`` built a ``rec[10]``
            // (40 bytes) described by a ``rec2`` tag (8-byte elements), and
            // every read of ``A%a`` past the second element returned
            // descriptor-adjacent bytes (1 3 5 7 9 81 -37630118 ...).
            //
            // F2018 7.3.2.2: all elements of an array have the array's
            // dynamic type.  A CHARACTER source keeps the ``T`` path — its
            // storage is a flat character buffer whose width is the
            // descriptor's ``len``, not a per-element object.
            if constexpr (std::is_same_v<SE, char>) {
                _assign_dense<T>(src, a, tag);
            } else {
                _assign_dense<SE>(src, a, tag);
            }
            (void)elen;
            return;
        }
        const size_t n = poly_count_of(a);
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        type = tag;
        // The storage allocated below is DENSE (this copy is
        // element-by-element), so the descriptor states that whatever the
        // SOURCE's association was — a materialized copy is contiguous by
        // construction (F2018 15.5.5.2's temporary).
        _reset_dense_strides();
        len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(src)
                                            : elen;
        // Shape comes from *src* (the rank-preserving operand), never from *a*
        // (which poly_arr_of may flatten to a rank-1 temporary).
        const int src_rank = _poly_result_rank(src);
        const int nd = N > 0 ? N : src_rank;
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            const bool from_src = d < src_rank;
            _ext[d] = from_src ? elem_extent_of(src, d) : static_cast<ptrdiff_t>(1);
            _lb[d] = from_src ? elem_lbound_of(src, d) : static_cast<ptrdiff_t>(1);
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
            for (size_t i = 0; i < n; ++i) {
                const auto& e = poly_elem_ref(a, i);
                const char* p = poly_char_ptr(e);
                const size_t plen = poly_value_len(e);
                const size_t cp = plen < el ? plen : el;
                if (cp) std::memcpy(d + i * el, p, cp);
                for (size_t k = cp; k < el; ++k) d[i * el + k] = ' ';
            }
            _data = d;
        } else {
            SE* d = new SE[n > 0 ? n : 1]();
            for (size_t i = 0; i < n; ++i)
                d[i] = static_cast<SE>(poly_elem_ref(a, i));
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
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        type = tag;
        // The storage this allocates is DENSE — MOLD= copies no value, it
        // just takes the operand's TYPE PARAMETERS and shape — so the
        // descriptor states that whatever the source's association was.
        _reset_dense_strides();
        len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(src) : elen;
        // Shape comes from *src* directly (never from a flattened temporary).
        const int src_rank = _poly_result_rank(src);
        const int nd = N > 0 ? N : src_rank;
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            const bool from_src = d < src_rank;
            _ext[d] = from_src ? elem_extent_of(src, d) : static_cast<ptrdiff_t>(1);
            _lb[d] = from_src ? elem_lbound_of(src, d) : static_cast<ptrdiff_t>(1);
        }
        if constexpr (N == 0) {
            for (int d = nd; d < f2c_max_rank; ++d) { _ext[d] = 0; _lb[d] = 1; }
        }
        has_lower = true;
        _data = _alloc_storage();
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
        poly r;
        r.data = _coord_byte_ptr(idx, static_cast<int>(sizeof...(rest) + 1));
        r.set_tag(type, len);
        return r;
    }

    // THE OBJECT A RANK-0 ASSOCIATION DENOTES (F2018 11.1.10): in a
    // ``RANK (0)`` case of a SELECT RANK the associate name is a SCALAR, so
    // a rank-erased polymorphic selector (``class(*), dimension(..)``) has
    // to answer for that case too — the same statement
    // ``fortran_array::scalar()`` makes for the monomorphic descriptor.
    //
    // The answer is the ELEMENT DESCRIPTOR, not the element itself: a
    // polymorphic value's declared type is not the whole story (its dynamic
    // type rides in the tag), and every polymorphic operation — assignment,
    // a type guard, a component read through the declared type — already
    // takes that descriptor.  ``element_as<T>`` for the finite form (whose
    // element type is stated) and ``element`` for the unlimited one (whose
    // is not); both read the rank-0 descriptor's single element at index 1,
    // the index space a rank-0 object has (F2018 9.5.3.2).
    //
    // Returned BY VALUE in both forms, and that is not a copy of the
    // OBJECT: the finite form's ``class_desc<T>`` is (pointer, tag) and the
    // unlimited form's ``poly`` is (pointer, tag, length), so a copy still
    // designates the selector's element and a write through it reaches it.
    auto scalar() const {
        if constexpr (std::is_void_v<T>) {
            poly r;
            r.data = _data;
            r.set_tag(type, len);
            return r;
        } else if (rank() == 0) {
            // A RANK-0 association IS the element: ``_data`` already points
            // at it (``poly_class_assoc`` / ``make_poly_scalar``), so
            // indexing through ``element_as(1)`` offsets it a second time
            // and describes whatever lies past it (measured:
            // gap_dg_PR100040's ``that = a`` wrote beside the object and the
            // caller's descriptor stayed unallocated).
            //
            // A DEALLOCATED rank-0 association (the INTENT(OUT) prologue of
            // a callee has just released it) still states its DECLARED type,
            // which is what makes the assignment below ALLOCATE it
            // (F2018 10.2.1.3).  The tag therefore falls back the same way
            // the array forms' do, instead of handing out a tagless
            // descriptor the write-through would then have nowhere to go.
            return class_desc<T>(static_cast<T*>(_data),
                                 type != nullptr ? type : tag_of<T>());
        } else {
            return element_as<T>(1);
        }
    }

    // A TYPED element descriptor, for a FINITE polymorphic array
    // (``class(t) :: v(:)``): ``v(i)`` is a polymorphic entity whose
    // DECLARED type is ``t`` and whose dynamic type is the array's own
    // (F2018 7.3.2.2 — one dynamic type for the whole array, which is what
    // makes reading the tag off the array correct).  Returning the scalar
    // ``class_desc<T>`` is what makes ``v(i)%component`` (through the
    // declared type, F2018 7.5.1), ``v(i) = value`` and ``select type (x =>
    // v(i))`` all reach the machinery that already states a finite
    // polymorphic SCALAR.
    template<typename E, typename... I>
    class_desc<E> element_as(ptrdiff_t i1, I... rest) const {
        const ptrdiff_t idx[] = {i1, static_cast<ptrdiff_t>(rest)...};
        E* p = static_cast<E*>(static_cast<void*>(
            _coord_byte_ptr(idx, static_cast<int>(sizeof...(rest) + 1))));
        return class_desc<E>(p, type);
    }

    // A SECTION whose result is RANK ONE while the base has more dimensions:
    // ``v(i, :)`` / ``v(:, j)`` on a rank-2 polymorphic array (F2018 9.5.3.3:
    // a subscript that is a triple or an elided bound selects a RANGE, and
    // the result's rank is the number of those; the subscripted dimensions
    // drop out).  ``slice`` below is the rank-1 BASE's own section, where
    // every dimension is a range — this overload is the mixed case, and it
    // exists because lowering emits the same ``v(k, sec)`` spelling for both.
    //
    // Rank 2 only, stated as a partial specialization below: a rank-N mixed
    // section needs the remaining dimensions walked at run time, and nothing
    // in this runtime states that yet.  Declining (no candidate) is the right
    // failure — an emitted call with no overload is a compile error naming
    // the shape, where a wrong-but-viable overload would silently index the
    // wrong elements.
    //
    // The result SHARES storage (a section is not a value) and carries the
    // base's element type, the runtime element length, and the stride that
    // makes consecutive result elements the selected ones.
    poly_array<1, T> operator()(int i1, all_bound) const;
    poly_array<1, T> operator()(all_bound, int i2) const;

    // A SECTION of a polymorphic array.  Two shapes, and the RESULT's rank is
    // what distinguishes them (F2018 9.5.3.3):
    //
    //   * ``il`` names ONE dimension's range — the rank-1 base's own section
    //     (``a(lo:hi[:st])``).  Only a rank-1 base can spell this, because
    //     there is only one dimension for the range to belong to.
    //   * ``il`` is EMPTY — every dimension elided, ``a(:,:)``.  That is not
    //     a rank-1 section of a higher-rank array: it selects the whole array
    //     and the result has the BASE's rank.  Lowering emits ``slice({})``
    //     for ``y(:,:)``, and reading it as the rank-1 form made the
    //     ``static_assert`` below fire on every rank-2 ``y(:,:)``
    //     (measured: gap_dg_class_allocate_22's ``reshape(y(:,:)%i, [12])``).
    //
    // The whole-array view: every dimension elided, ``a(:)`` / ``a(:,:)``.
    // Not a section — the result has the BASE's rank and shape.
    poly_array<N, T> whole() const {
        poly_array<N, T> r;
        r.type = type;
        r.len = len;
        r._data = _data;
        r._rank = _rank;
        r._stride = _stride;
        r._has_strides = _has_strides;
        for (int d = 0; d < f2c_max_rank; ++d) {
            r._strides[d] = _strides[d];
        }
        r.has_lower = has_lower;
        r.owns = false;
        for (int d = 0; d < N; ++d) {
            r._ext[d] = _ext[d];
            r._lb[d] = _lb[d];
        }
        return r;
    }
    // The one-range form exists only for a rank-1 base (see the note above).
    // An EMPTY list is the whole-array view at any rank; a non-empty list at
    // rank > 1 is not spellable here (the mixed form goes through the call
    // operator), so it falls back to the whole-array view rather than walk a
    // dimension this overload cannot name.
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    poly_array<1, T> slice(std::initializer_list<int> il) const {
        if (il.size() == 0) return whole();
        auto it = il.begin();
        int lo = il.size() >= 1 ? it[0] : 1;
        int hi = il.size() >= 2 ? it[1] : lo;
        int st = il.size() >= 3 && it[2] ? it[2] : 1;
        poly_array<1, T> r;
        r.type = type;
        r.len = len;
        r._lb[0] = 1;
        r.has_lower = false;
        // The step an ELEMENT of this association is away from the previous
        // one, in elements of the descriptor's array: the base association
        // may itself be stepped (``p => v(1:10:3)``), and a section of it
        // scales that step rather than replacing it.
        const ptrdiff_t out_st = static_cast<ptrdiff_t>(st) * _stride;
        // The section keeps the ASSOCIATION's own step and shares the base's
        // storage — a section is not a value.
        const ptrdiff_t start_idx[1] = {static_cast<ptrdiff_t>(lo)};
        r._data = _coord_byte_ptr(start_idx, 1);
        r._ext[0] = section_count(lo, hi, st);
        r._set_strides(&out_st, 1);
        r.owns = false;
        return r;
    }

    template<int M = N, std::enable_if_t<(M > 1), int> = 0>
    poly_array<N, T> slice(std::initializer_list<int>) const {
        return whole();
    }

    // Fortran SUBSCRIPT notation, the protocol every array container in this
    // runtime states: ``s({lo, hi[, st]})`` is the brace section ``slice``
    // already implements, and an ELIDED bound is one of the open-bound tags
    // — each resolved here against this object's own span, exactly as
    // ``ptr_array``'s overloads resolve them.  A designator of a ``class``
    // array therefore lowers to the same spelling as one of any other array;
    // without the call operator the emitted ``this_(f2c::sec::from(ic))``
    // had no candidate (measured: gap_dg_pointer_array_4).
    poly_array<1, T> operator()(std::initializer_list<int> il) const {
        return slice(il);
    }
    poly_array<1, T> operator()(all_bound) const {
        return slice({static_cast<int>(_lb[0]),
                      static_cast<int>(_lb[0] + _ext[0] - 1)});
    }
    poly_array<1, T> operator()(upto_bound t) const {
        return slice({static_cast<int>(_lb[0]), t.hi});
    }
    poly_array<1, T> operator()(from_bound t) const {
        return slice({t.lo, static_cast<int>(_lb[0] + _ext[0] - 1)});
    }

    // The CHARACTER view: preserves runtime rank, lower bounds, and
    // per-dimension signed byte strides.
    fstrs_view char_view() const {
        const int nd = _nd();
        fstrs_view v(static_cast<char*>(_data), len, _ext, nd, _lb, nd);
        if (_has_strides || _stride != 1) {
            ptrdiff_t bs[f2c_max_rank] = {};
            for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
                bs[d] = elem_stride(d) * static_cast<ptrdiff_t>(len);
            }
            v.set_byte_strides(bs, nd);
        }
        return v;
    }

    // A TYPED view over the storage — what a SELECT TYPE branch binds the
    // associate name to (F2018 11.1.3: inside the branch the name has the
    // guard's declared type).
    //
    // ``R`` is the rank the VIEW states, and it defaults to ``N``.  The two
    // differ for exactly one caller: inside a SELECT RANK ``RANK (n)`` case
    // the associate name denotes a rank-*n* object (F2018 11.1.10), while a
    // rank-erased ``class(*), dimension(..)`` selector has ``N == 0`` — so a
    // defaulted view would build an ``arr<U, 0>``, whose extent list is
    // empty and whose element count is one.  Measured: gap_dg_select_rank_1's
    // ``rank (3)`` case, whose ``sum(c)`` answered 1 instead of 36.
    template<typename U, int R = N>
    ptr_array<U, R> view() const {
        ptr_array<U, R> r;
        r.data_ = static_cast<U*>(_data);
        r.size_ = capacity();
        r.assoc_ = (_data != nullptr);
        r.owns_ = false;
        r.stride_ = static_cast<int>(elem_stride(0));
        r.lb_ = (R > 0) ? static_cast<int>(_lb[0]) : 1;
        int e[7] = {0, 0, 0, 0, 0, 0, 0};
        for (int d = 0; d < R && d < 7; ++d) {
            e[d] = static_cast<int>(_ext[d]);
            r.lbs_[d] = static_cast<int>(_lb[d]);
        }
        r.set_shape(R, e);
        for (int d = 0; d < R && d < 7; ++d) {
            r.steps_[d] = static_cast<int>(elem_stride(d));
        }
        return r;
    }

    // ── The DECLARED-type surface (``class(t)`` arrays only) ──
    // ``class(t) :: v(:)`` states its element type, so the array has the
    // same relationships to ``t`` that any typed array has: its storage IS
    // ``t``'s, a whole-array use can walk it as an ``arr<t, N>``, and an
    // element is the tag-carrying SCALAR descriptor of ``t``.  Every member
    // below states exactly that, and only for the finite form (``T`` is not
    // ``void``) — a ``class(*)`` array has no declared type to state, and
    // asking it for one is a build error rather than a silent ``void``.
    //
    // They are spelled as the members every other array in this runtime
    // already has (``base()``, ``to_arr()``, ``operator()``), so the generic
    // helpers that read arrays by SHAPE — ``elem_ptr_of``, ``poly_data_of``,
    // ``from_contiguous``, ``part_ref`` — reach a finite polymorphic array
    // without a special case each.
    template<typename U = T, std::enable_if_t<!std::is_void_v<U>, int> = 0>
    T* base() const { return static_cast<T*>(_data); }

    // The materialized ARRAY VALUE the reference denotes — a COPY, because
    // that is what a Fortran temporary is (F2018 15.5.5.2): the call site
    // declares it, the callee may write into it, and the copy-back (if any)
    // is stated separately.  Handing out a non-owning view here would alias
    // the source object and turn every "temporary" into an association.
    template<typename U = T, std::enable_if_t<!std::is_void_v<U>, int> = 0>
    arr<T, N> to_arr() const {
        // OWNING, and shaped like this object: the container is built from
        // the recorded extents and lower bounds, then filled element by
        // element through the strided accessor (the elements are the
        // dynamic type's size, so the copy must go through it too).
        std::array<int, N> dims{}, lbs{};
        for (int d = 0; d < N; ++d) {
            dims[d] = static_cast<int>(_ext[d]);
            lbs[d] = static_cast<int>(_lb[d]);
        }
        arr<T, N> r(dims, lbs, {});
        for (int i = 0; i < static_cast<int>(capacity()); ++i)
            r.flat_elem(i) = flat_elem(i);
        return r;
    }

    // The DECLARED-type element at FLAT index *i* (0-based, counted from the
    // first element), which is the accessor ``f2c::part_ref`` walks a
    // container through.  The step between elements is the TAG's storage
    // size, not ``sizeof(T)``: a ``class(t)`` array whose dynamic type is an
    // EXTENSION stores objects LARGER than ``t`` (F2018 7.3.2.2 — every
    // element has the array's dynamic type), so the declared type's bytes
    // sit at the head of each of them and a walk by ``sizeof(T)`` would read
    // the middle of one object as the next.  That is exactly the fact a
    // ``strided`` view cannot express and this accessor can.
    template<typename U = T, std::enable_if_t<!std::is_void_v<U>, int> = 0>
    U& flat_elem(int i) const {
        return *reinterpret_cast<U*>(
            _flat_byte_ptr(static_cast<size_t>(i)));
    }

    // The i-th element as a POLYMORPHIC DESCRIPTOR, tagged with THIS ARRAY's
    // dynamic type.
    //
    // F2018 7.3.2.2: a polymorphic array has ONE dynamic type for all of its
    // elements, and it is the type the whole array was allocated with — not
    // the DECLARED type of any one element.  ``flat_elem`` hands out the
    // element at the declared type, so a caller that then builds a
    // ``class_desc`` from it (``make_class_desc_tagged``, whose T&& overload
    // tags by the object's own static type) labels every element with the
    // DECLARED type.  A ``class(person), allocatable :: committee(:)``
    // filled with ``officer`` objects then dispatched every element to
    // ``class default`` — the guard asked for ``officer`` and the tag said
    // ``person`` (measured: gap_dg_dtio_7, whose defined-I/O read fell into
    // ``prf``'s ``class default`` and executed its ``STOP 1``).
    //
    // ``element_as`` states the same rule for a subscripted reference; this
    // is its FLAT-index twin, for the walkers that count elements without
    // knowing the shape (an array item's per-element transfer).
    template<typename U = T, std::enable_if_t<!std::is_void_v<U>, int> = 0>
    class_desc<U> flat_elem_desc(int i) const {
        return class_desc<U>(static_cast<U*>(
            static_cast<void*>(_flat_byte_ptr(static_cast<size_t>(i)))),
            type);
    }

    // The unlimited form (``class(*)``) has no declared type to name, so its
    // element descriptor is the ``poly`` the whole array already is — built
    // the same way ``scalar()`` builds its rank-0 answer.
    template<typename U = T, std::enable_if_t<std::is_void_v<U>, int> = 0>
    poly flat_elem_desc(int i) const {
        poly r;
        r.data = _flat_byte_ptr(static_cast<size_t>(i));
        r.type = type;
        r.len = len;
        return r;
    }

    // ``v(:) = value_array`` on an UNLIMITED polymorphic (``class(*)``)
    // array.  The target has no declared element type to say what its
    // elements are, so the DYNAMIC type comes from the SOURCE — which is
    // exactly F2018 10.2.1.3: an allocatable variable is allocated with
    // expr's bounds and, being unlimited polymorphic, takes expr's dynamic
    // type as well (7.3.2.2 makes every element that type).
    //
    // A source that is ITSELF a polymorphic array states its tag on the
    // descriptor; anything else states it by its C++ element type, which is
    // that value's type.  Both answers are read here rather than assumed, so
    // a ``class(*)`` target takes an extension's storage whole instead of
    // slicing it to a guessed declared type.
    //
    // Without this arm the call had no candidate at all — the arm below is
    // gated on a NON-void element, and the nullary ``poly_array`` copy
    // assignment takes only a same-typed source (measured:
    // gap_dg_pr84869's ``allocate(z, source=f())`` with
    // ``class(*), allocatable :: z(:)`` and an array-valued
    // ``class(t), allocatable`` result, "no match for 'operator='
    // (f2c::poly_array<1, void> and f2c::poly_array<1, t>)").
    template<typename A,
             std::enable_if_t<!std::is_same_v<std::decay_t<A>,
                                              poly_array>
                              && !std::is_same_v<std::decay_t<A>,
                                                 std::nullptr_t>
                              && !std::is_same_v<std::decay_t<A>,
                                                 null_ptr_t>, int> = 0>
    poly_array& operator=(const A& src) {
        assign_from(src, poly_source_tag(src));
        return *this;
    }

    // ``v = value`` on a finite polymorphic array: a SCALAR value is
    // assigned to EVERY element (F2018 10.2.1.3, the same expansion a
    // monomorphic array performs) and the array keeps its shape; an
    // unallocated one takes a single element.
    //
    // The stored elements are the VALUE's own type, which the caller states
    // as *tag* — not the declared element type, and not necessarily the same
    // size.  F2018 9.7.1.2 makes ``ALLOCATE(v(3,3), SOURCE=thytype(...))``
    // give the object SOURCE's dynamic type, and 7.3.2.2 makes every element
    // that type, so an EXTENSION source must be stored whole in storage sized
    // for it.  Storing through ``const T&`` (the shape this signature used
    // to have) sliced the value — the extension's own components were
    // dropped before the copy — and the element walk stepped ``sizeof(T)``
    // through a buffer the tag described as ``sizeof(extension)`` (measured:
    // gap_dg_select_rank_1's ``allocate(c(3,3), source=thytype(99.0,42))``,
    // whose ``v%i .ne. 42`` check could never pass).
    //
    // So the storage is (re)allocated at the TAG's element size whenever the
    // object does not already hold that type, and each element is written at
    // the stride the tag implies — the same ``stride() * _stride``
    // ``flat_elem`` walks with, so writer and reader cannot disagree.
    template<typename V, typename U = T,
             std::enable_if_t<!std::is_void_v<U>, int> = 0>
    void assign_scalar(const V& v, const poly_type* tag) {
        if (_data == nullptr) {
            _ext[0] = 1;
            _lb[0] = 1;
            for (int d = 1; d < _nd(); ++d) { _ext[d] = 1; _lb[d] = 1; }
            has_lower = false;
        } else if (type != tag || stride() != tag->size) {
            // The dynamic type is changing (or the storage was sized for a
            // different one): the existing buffer cannot hold these elements.
            if (type != nullptr && owns) _destroy_storage();
            _data = nullptr;
        }
        type = tag;
        if (_data == nullptr) {
            _data = _alloc_storage();
            owns = true;
        }
        const size_t n = count_of_shape();
        for (size_t i = 0; i < n; ++i) {
            if constexpr (std::is_trivially_copyable_v<V>) {
                std::memcpy(_flat_byte_ptr(i), &v, sizeof(V));
            } else {
                *reinterpret_cast<V*>(_flat_byte_ptr(i)) = v;
            }
        }
    }

    // ``v(i, j, ...)`` — ONE element, as the scalar descriptor of the
    // declared type, so ``v(i)%component`` (F2018 7.5.1: the components are
    // the DECLARED type's), ``v(i) = value`` and ``select type (x => v(i))``
    // all reach the machinery that already states a finite polymorphic
    // SCALAR.
    template<typename... I,
             std::enable_if_t<(std::is_integral_v<std::decay_t<I>> && ...)
                              && !std::is_void_v<T>, int> = 0>
    class_desc<T> operator()(I... idx) const {
        const ptrdiff_t at[sizeof...(idx) ? sizeof...(idx) : 1]
            = {static_cast<ptrdiff_t>(idx)...};
        return class_desc<T>(
            static_cast<T*>(static_cast<void*>(
                _coord_byte_ptr(at, static_cast<int>(sizeof...(idx))))),
            type);
    }

    // ``v(i, j, ...)`` on an UNLIMITED polymorphic array (``class(*)``):
    // one element as a non-owning scalar ``f2c::poly`` carrying the array's
    // dynamic type and CHARACTER length.
    template<typename... I,
             std::enable_if_t<(std::is_integral_v<std::decay_t<I>> && ...)
                              && std::is_void_v<T>, int> = 0>
    poly operator()(I... idx) const {
        const ptrdiff_t at[sizeof...(idx) ? sizeof...(idx) : 1]
            = {static_cast<ptrdiff_t>(idx)...};
        poly p;
        p.bind_elem(_coord_byte_ptr(at, static_cast<int>(sizeof...(idx))),
                    type, len);
        return p;
    }

    template<typename... A,
             std::enable_if_t<sizeof...(A) == N
                              && (std::is_same_v<std::decay_t<A>, all_bound> && ...), int> = 0>
    const poly_array<N, T>& operator()(A...) const {
        return *this;
    }

    // ``ALLOCATE(v(dims), SOURCE=p)`` where *p* is a polymorphic scalar
    // descriptor (``class(t)`` or ``class(*)``): resize storage for *p*'s
    // dynamic type and clone *p*'s dynamic value into each element.
    template<typename U, typename Dummy = T,
             std::enable_if_t<!std::is_void_v<Dummy>, int> = 0>
    void assign_scalar_class(const class_desc<U>& src) {
        const poly_type* rtag = src.resolved_tag();
        const poly_type* t_src = rtag ? rtag : tag_of<U>();
        if (src.data == nullptr || t_src == nullptr) return;
        if (_data == nullptr) {
            _ext[0] = 1;
            _lb[0] = 1;
            for (int d = 1; d < _nd(); ++d) { _ext[d] = 1; _lb[d] = 1; }
            has_lower = false;
        } else if (type != t_src || stride() != t_src->size) {
            if (type != nullptr && owns) _destroy_storage();
            _data = nullptr;
        }
        type = t_src;
        if (_data == nullptr) {
            _data = _alloc_storage();
            owns = true;
        }
        const size_t n = count_of_shape();
        for (size_t i = 0; i < n; ++i) {
            void* cloned = t_src->clone ? t_src->clone(src.data, 1) : nullptr;
            char* dst_slot = _flat_byte_ptr(i);
            if (cloned != nullptr) {
                // Ownership of the clone's members transfers BITWISE to the
                // element slot; the clone's destructor must not run (the
                // slot's element destructor owns that value now), so only
                // the allocation is handed back.
                std::memcpy(dst_slot, cloned, t_src->size);
                scalar_free_raw(cloned);
            } else {
                std::memcpy(dst_slot, src.data, t_src->size);
            }
        }
    }

    template<typename A>
    int resize_like(const A& a) {
        const auto& av = poly_arr_of(a);
        if (_data != nullptr && type != nullptr && owns) {
            _destroy_storage();
        }
        _data = nullptr;
        _reset_dense_strides();
        const int nd = N > 0 ? N : static_cast<int>(_f2c_array_rank(av));
        if (N == 0) _rank = nd;
        for (int d = 0; d < nd; ++d) {
            _ext[d] = static_cast<ptrdiff_t>(av.extent(d));
            _lb[d] = static_cast<ptrdiff_t>(av.lbound(d));
        }
        if constexpr (N == 0) {
            for (int d = nd; d < f2c_max_rank; ++d) { _ext[d] = 0; _lb[d] = 1; }
        }
        has_lower = true;
        if (type != nullptr) {
            _data = _alloc_storage();
            owns = true;
        }
        return 0;
    }
};

template <int N, typename T>
struct is_abi_descriptor<poly_array<N, T>> : std::true_type {};

template <int N, typename T>
struct array_traits<poly_array<N, T>> {
    using _pa = poly_array<N, T>;
    static constexpr bool is_array = true;
    using value_type = T;
    static constexpr int static_parent_rank = (N > 0 ? N : dynamic_rank);
    static constexpr int static_result_rank = (N > 0 ? N : dynamic_rank);
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const _pa& a) { return a.rank(); }
    static std::size_t size(const _pa& a) { return a.size(); }
    static std::ptrdiff_t extent(const _pa& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const _pa& a, int d) { return a.lbound(d); }
    static bool runtime_contiguous(const _pa& a) { return a.contiguous(); }
    template<typename U = T, std::enable_if_t<!std::is_void_v<U>, int> = 0>
    static const U& flat_elem(const _pa& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
};

// ── A POINTER ARRAY associated with a POLYMORPHIC section ──
// ``v => this(ic:)`` where ``this`` is ``class(*), target :: this(:)``.
// Inside a SELECT TYPE branch the associate name has the BRANCH's declared
// type (F2018 11.1.3), so the polymorphic buffer is that type's storage and
// the association takes the section's own bounds (1-based, F2018 9.7.1.1).
// The sibling overloads bind an ``arr`` section and a descriptor
// ``slice_view``; without this one the call had no candidate (measured:
// gap_dg_pointer_array_4).
template <typename T, int Rank, int N, typename P>
inline void ptr_array_bind_section(ptr_array<T, Rank>& p, const poly_array<N, P>& s) {
    const std::size_t n = s.capacity();
    p.data_ = n > 0 ? static_cast<T*>(s.data()) : nullptr;
    p.size_ = n;
    p.owns_ = false;
    // A SECTION is an ASSOCIATION: the status is its own fact (F2018 16.9.160
    // p1 — a zero-SIZED target is associated with no element address), not
    // ``data_ != nullptr``.  See the arr overload in array_v2.h.
    p.assoc_ = true;
    const ptrdiff_t elem_st = s.elem_stride();
    p.stride_ = static_cast<int>(elem_st);
    p.lb_ = 1;
    p.lbs_[0] = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    for (int k = 0; k < N && k < 7; ++k) {
        _e[k] = static_cast<int>(s.extent(k));
        p.lbs_[k] = 1;
    }
    p.set_shape(N, _e);
    for (int k = 0; k < N && k < 7; ++k) {
        p.steps_[k] = static_cast<int>(s.elem_stride(k));
    }
}

// Polymorphic array pointer bound to a section of a polymorphic array.
template <int N, typename T, int M, typename U>
inline void ptr_array_bind_section(poly_array<N, T>& p, const poly_array<M, U>& s) {
    if (p._data != nullptr && p.type != nullptr && p.owns) {
        p._destroy_storage();
    }
    p._data = s._data;
    p.type = s.type;
    p.len = s.len;
    p._stride = s._stride;
    p._has_strides = s._has_strides;
    for (int d = 0; d < f2c_max_rank; ++d) {
        p._strides[d] = s._strides[d];
    }
    if constexpr (N == 0) p._rank = s._nd();
    const int nd = p._nd();
    const int src_nd = s._nd();
    for (int d = 0; d < nd; ++d) {
        p._ext[d] = (d < src_nd) ? s._ext[d] : 1;
        p._lb[d] = 1;
    }
    p.has_lower = false;
    p.owns = false;
}

// The ARRAY descriptor half of the array-constructor shape answer
// (``is_array_descriptor``, declared in fortran_descriptor.h beside the
// accessors it selects).  A ``poly_array`` is a sequence of elements; the
// scalar descriptors are not.
template <int N, typename T>
struct is_array_descriptor<poly_array<N, T>> : std::true_type {};

//: ``target_value`` for a ``class(t)`` descriptor — the POINTEE's value, the
//: same inquiry ``common.h``'s ``scalar_ptr`` overload answers.
//:
//: That overload is the only one, because a ``class_desc`` is not a
//: ``scalar_ptr`` (it carries a dynamic-type tag where ``scalar_ptr`` carries
//: none, and the two have deliberately different layouts — see the note on
//: ``class_desc``).  Passing a polymorphic object where the declared-type
//: wrapper was expected therefore found no candidate at all: "no matching
//: function for call to 'target_value(f2c::class_desc<base>&)'"
//: (measured: gap_dg_class_76's ``f2c::make_poly(target_value(thing), ...)``).
//:
//: The answer is the object the descriptor designates, read the one way this
//: container states it.  A descriptor holding nothing has no value to hand
//: over; that is the same condition ``ALLOCATED`` reports, so the caller's own
//: guard is the authority and this returns a default-constructed ``T`` rather
//: than inventing storage.
template<typename T>
inline T target_value(const class_desc<T>& d) {
    return d.data ? *d.data : T{};
}

//: The ac-value accessors for a polymorphic array, stated HERE because
//: ``poly_array`` is defined in this header and the generic forms in
//: ``fortran_descriptor.h`` ask only ``data()``/``capacity()``.  Those two are
//: right for a container whose elements ARE its storage, but a ``poly_array``
//: stores EACH ELEMENT behind the array's own dynamic-type tag, and its
//: ``data()`` is a ``void*`` — so the generic pair put a ``void*`` through
//: ``push_elems``, which does ``v.data()[i]`` on it: "'void*' is not a
//: pointer-to-object type" (measured: gap_dg_dependency_60, whose
//: ``z%a = [t(1),t(2),t(3)]`` builds the constructor from a
//: ``poly_array<1, t>``).
//:
//: The typed view is the one the struct ALREADY states for this purpose —
//: ``base()`` returns ``T*`` over the same storage, exactly like the
//: ``fortran_array`` specialization above.  The COUNT is the element count,
//: which is ``size()``; ``capacity()`` answers the same number for this
//: container but ``size()`` is the accessor Fortran asks the question with.
template <typename T, int N>
inline const T* ac_value_data(const poly_array<N, T>& v) { return v.base(); }
template <typename T, int N>
inline ptrdiff_t ac_value_count(const poly_array<N, T>& v) {
    return static_cast<ptrdiff_t>(v.size());
}

// A NON-OWNING descriptor with the same storage and tag as *src* but the
// EXTENTS of the DUMMY's own declaration (F2018 15.5.2.4: an explicit-shape
// dummy is associated with exactly its own element count).  Used at the
// callee's ABI binding, so a ``class(t) :: x(2)`` dummy answers SIZE(x) = 2
// whatever the actual's shape — the actual's storage is still what it
// designates, so writes reach the caller.
template<int N, typename T>
inline poly_array<N, T> poly_array_shaped(const poly_array<N, T>& src,
                                          std::initializer_list<ptrdiff_t> ext,
                                          std::initializer_list<ptrdiff_t> lbs
                                              = {}) {
    poly_array<N, T> p;
    p._data = src._data;
    p.type = src.type;
    p.len = src.len;
    p._rank = src._rank;
    p._stride = src._stride;
    p._has_strides = src._has_strides;
    for (int d = 0; d < f2c_max_rank; ++d) {
        p._strides[d] = src._strides[d];
    }
    p.has_lower = true;
    p.owns = false;
    auto ei = ext.begin();
    auto li = lbs.begin();
    for (int d = 0; d < N; ++d) {
        p._ext[d] = (ei != ext.end()) ? *ei++ : src._ext[d];
        p._lb[d] = (li != lbs.end()) ? *li++
                                     : static_cast<ptrdiff_t>(src._lb[d]);
    }
    return p;
}

// ``v(i, :)`` / ``v(:, j)`` on a RANK-2 polymorphic array: the mixed section
// whose result is rank one because exactly one subscript is a range
// (F2018 9.5.3.3 — the result's rank is the number of range subscripts, and a
// subscripted dimension drops out).  The result SHARES the base's storage,
// states the base's element type and length, and carries the stride that
// makes consecutive result elements the selected ones.
//
// Rank 2 only.  A rank-N mixed section would have to walk the remaining
// dimensions at run time, and nothing here states that yet — declining means
// an emitted ``v(i, sec)`` on a rank-3 descriptor is a compile error naming
// the shape rather than a silent walk of the wrong elements.
template<int N, typename T>
inline poly_array<1, T> poly_array<N, T>::operator()(int i1, all_bound) const {
    static_assert(N == 2, "mixed section operator() is stated for rank 2 only");
    poly_array<1, T> r;
    r.type = type;
    r.len = len;
    r.has_lower = false;
    r.owns = false;
    r._lb[0] = 1;
    const ptrdiff_t idx[2] = {static_cast<ptrdiff_t>(i1), _lb[1]};
    r._data = _coord_byte_ptr(idx, 2);
    r._ext[0] = _ext[1];
    const ptrdiff_t st = elem_stride(1);
    r._set_strides(&st, 1);
    return r;
}

template<int N, typename T>
inline poly_array<1, T> poly_array<N, T>::operator()(all_bound, int i2) const {
    static_assert(N == 2, "mixed section operator() is stated for rank 2 only");
    poly_array<1, T> r;
    r.type = type;
    r.len = len;
    r.has_lower = false;
    r.owns = false;
    r._lb[0] = 1;
    const ptrdiff_t idx[2] = {_lb[0], static_cast<ptrdiff_t>(i2)};
    r._data = _coord_byte_ptr(idx, 2);
    r._ext[0] = _ext[0];
    const ptrdiff_t st = elem_stride(0);
    r._set_strides(&st, 1);
    return r;
}

// ``p => t(lo:hi:st)`` — a POINTER association with a SECTION of a
// polymorphic array (F2018 9.7.1 R927).  The pointer shares the section's
// own elements and keeps its STEP, which is what IS_CONTIGUOUS reads (a
// strided association is not contiguous).  An ELIDED bound arrives as the
// runtime's sentinel and is resolved against the TARGET's own span, exactly
// as every other section spelling here resolves it.
template<int N, typename T>
inline void poly_bind_ptr_section(poly_array<N, T>& p,
                                  const poly_array<N, T>& t,
                                  int lo, int hi, int st) {
    int lb = static_cast<int>(t.lbound(0));
    int ub = static_cast<int>(t.lbound(0) + t.extent(0) - 1);
    int a = (lo == sec_elided) ? lb : lo;
    int b = (hi == sec_elided) ? ub : hi;
    int d = (st == sec_elided || st == 0) ? 1 : st;
    p.bind_from(t.slice({a, b, d}));
}

//: The same POINTER association where the POINTER is a TYPED (non-polymorphic)
//: array — ``p => v(lo:hi:st)`` with ``v`` polymorphic and ``p`` a
//: ``ptr_array``/``arr`` of the branch's declared type.
//:
//: A SELECT TYPE branch rebinds a typed pointer to a slice of the polymorphic
//: object it selected (F2018 11.1.3: inside the branch the associate name has
//: the guard's type).  Lowering emits ONE spelling for both sides — the
//: address is the same array — so the typed-target form has to exist beside
//: the polymorphic one: without it the emitted call had no candidate at all
//: ("no matching function for call to poly_bind_ptr_section(ptr_array<float>&,
//: poly_array<1, void>&, ...)", measured: gap_dg_pointer_array_4).
//:
//: The slice is taken with the POLYMORPHIC descriptor's own bounds (the elided
//: sentinels resolve against ITS span), then bound with the typed binder,
//: which is the rule the two-sided spellings already use.
template<int N, typename T, int Rank, typename P>
inline void poly_bind_ptr_section(ptr_array<T, Rank>& p, const poly_array<N, P>& t,
                                  int lo, int hi, int st) {
    const int lb = static_cast<int>(t.lbound(0));
    const int ub = static_cast<int>(t.lbound(0) + t.extent(0) - 1);
    const int a = (lo == sec_elided) ? lb : lo;
    const int b = (hi == sec_elided) ? ub : hi;
    const int d = (st == sec_elided || st == 0) ? 1 : st;
    // ``slice`` is the rank-1 section (this association is stated over the
    // LEADING dimension, which is the only one ``lo/hi/st`` describe).
    ptr_array_bind_section(p, t.slice({a, b, d}));
}

// MOVE_ALLOC between two unlimited-polymorphic ARRAY descriptors: the tag
// and the shape travel with the descriptor itself (the scalar overload
// above, for the rank-N case).
template<int N, typename T>
inline void poly_move_alloc(poly_array<N, T>& from, poly_array<N, T>& to) {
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

// Dynamic-type F2018 finalization dispatchers for polymorphic descriptors.
inline void poly_finalize(poly& p) {
    const poly_type* tag = p.resolved_tag();
    if (p.data != nullptr && tag != nullptr && tag->finalize_scalar != nullptr) {
        tag->finalize_scalar(p.data);
    }
}

template<typename T>
inline void poly_finalize(class_desc<T>& d) {
    if (d.data == nullptr) return;
    const poly_type* rtag = d.resolved_tag();
    const poly_type* t = rtag != nullptr ? rtag : tag_of<T>();
    if (t != nullptr && t->finalize_scalar != nullptr) {
        t->finalize_scalar(d.data);
    }
}

template<int N, typename T>
inline void poly_finalize(poly_array<N, T>& a) {
    a.finalize_elements();
}

inline void poly_finalize(fortran_char&) {}

inline void poly_reset_default(poly& p) {
    const poly_type* tag = p.resolved_tag();
    if (p.data == nullptr || tag == nullptr) return;
    if (tag->reset != nullptr) {
        tag->reset(p.data);
    }
}

template<typename T>
inline void poly_reset_default(class_desc<T>& d) {
    if (d.data == nullptr) return;
    const poly_type* rtag = d.resolved_tag();
    const poly_type* t = rtag != nullptr ? rtag : tag_of<T>();
    if (t != nullptr && t->reset != nullptr) {
        t->reset(d.data);
    }
}

template<int N, typename T>
inline void poly_reset_default(poly_array<N, T>& a) {
    a.reset_elements();
}

// MOVE_ALLOC(FROM, TO) with a CONCRETE array source and an unlimited-
// polymorphic array target (F2018 16.9.137).  Same statement as the scalar
// overload above, one rank up: TO takes FROM's allocation, shape and
// dynamic type, and FROM is left deallocated.  The dynamic type is FROM's
// DECLARED type — the token the lowering supplies, because the C++ type
// alone cannot state it.  FROM is an ABI descriptor or an owning array, so
// the transfer is spelled through the target's own ``assign_from`` (which
// reads the container's storage) and the source's own ``deallocate``.
template<typename A, int N, typename T>
inline void poly_move_alloc(A& from, poly_array<N, T>& to, const poly_type* tag) {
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

// The EXTENT-ONLY spelling: an explicit-shape dummy that states its shape
// and nothing else about the association.
//
// The full form's parameter order puts ``elen`` between the bounds and the
// extents, so a caller with an extent to state would have to name the
// element-length sentinel — a runtime constant no lowering site may spell.
// This overload keeps that sentinel here, where it belongs.
template<int N, typename A>
inline poly_array<N> poly_array_view(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs,
        std::initializer_list<ptrdiff_t> extents,
        bool /*extent_form*/) {
    return poly_array_view<N>(src, tag, lbs, POLY_LEN_FROM_VALUE, extents);
}

// The same, with the DUMMY's declared EXTENT.
//
// An EXPLICIT-shape dummy associates only as many elements as its own extent
// states (F2018 15.5.2.4), even when the actual's section is longer: the
// callee's walk is bounded by its declaration, not by what the caller
// happened to pass.  ``make_poly_array`` took the copy-in temporary's whole
// shape, so ``call d3(f(1:27:4), 27/4)`` over ``class(foo) :: x(n)`` with
// n = 6 negated SEVEN elements — the seventh never should have been touched
// (measured: gap_dg_class_dummy_11, STOP 7, where gfortran negates six).
//
// The elements the dummy does NOT denote are still the actual's, so the
// descriptor keeps the actual's data pointer and only its extent is
// restated; the copy-in temporary the caller declared holds every element,
// so nothing is read past it.
// The EXTENT-ONLY spelling — see the sibling on ``poly_array_view``.
template<int N, typename A>
inline poly_array<N> make_poly_array(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs,
        std::initializer_list<ptrdiff_t> extents,
        bool /*extent_form*/) {
    return make_poly_array<N>(src, tag, lbs, POLY_LEN_FROM_VALUE, extents);
}

template<int N, typename A>
inline poly_array<N> make_poly_array(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs,
        size_t elen,
        std::initializer_list<ptrdiff_t> extents) {
    poly_array<N> p = make_poly_array<N>(src, tag, lbs, elen);
    auto ei = extents.begin();
    for (int d = 0; d < N && ei != extents.end(); ++d) {
        if (*ei >= 0) p._ext[d] = *ei;
        ++ei;
    }
    return p;
}

// ── An ALLOCATABLE scalar bound to an assumed-rank dummy ──
//
// F2018 15.5.5.2 p3: an ALLOCATABLE dummy is associated with the ACTUAL's
// own object, so what the callee ALLOCATEs or DEALLOCATEs must be visible in
// the caller afterwards.  The two C++ objects are NOT layout-compatible — a
// scalar ``class(*)`` is ``poly`` (four words) and the dummy's slot is the
// rank-erased ``poly_array<0>`` — so the association crosses as a DESCRIPTOR
// over the same target and is copied back after the call, the same rule
// ``_emit_intent_out_deallocs``' sibling copy-out states for a copy-in
// temporary.
//
// ``_owns`` is set TRUE although this descriptor did not allocate: the
// storage belongs to the CALLER's object, and the callee's INTENT(OUT)
// prologue releases it through ``deallocate()``, which only acts on a
// descriptor that says it owns what it points at.  Stating false would make
// that prologue a no-op and leak the allocation.
inline poly_array<0> poly_scalar_assoc(poly& p) {
    poly_array<0> d;
    d._data = p.data;
    d.type = p.resolved_tag();
    d.len = p.char_len();
    d._rank = 0;
    d._ext[0] = 1;
    d._lb[0] = 1;
    d.has_lower = true;
    d._stride = 1;
    d.owns = true;
    return d;
}

// The association copied back into the caller's scalar object: the callee
// may have deallocated it (``_data == nullptr``), re-allocated it, or left it
// alone, and the caller's ``poly`` must state the same thing.
inline void poly_scalar_sync(const poly_array<0>& d, poly& p) {
    p.data = d._data;
    p.set_tag(d.type, d.len);
}

// ── The FINITE polymorphic (``class(t)``) half of the same association ──
//
// Same paragraph, same reason: an ALLOCATABLE assumed-rank dummy is
// associated with the caller's object (F2018 15.5.5.2 p3).  Here the object
// is a two-word ``class_desc<T>`` while the dummy's slot is the rank-erased
// ``poly_array<0, T>`` — different layouts, so the association crosses as a
// descriptor over the same ``data`` (and its tag) and is synced back.
template<typename T>
inline poly_array<0, T> poly_class_assoc(class_desc<T>& c) {
    poly_array<0, T> d;
    d._data = c.data;
    const poly_type* rtag = c.resolved_tag();
    d.type = rtag != nullptr ? rtag : tag_of<T>();
    d._rank = 0;
    d._ext[0] = 1;
    d._lb[0] = 1;
    d.has_lower = true;
    d._stride = 1;
    // The storage is the CALLER's, and the callee's INTENT(OUT) prologue
    // releases it through ``deallocate()``, which acts only on a descriptor
    // that says it owns what it points at.
    d.owns = true;
    return d;
}

template<typename T>
inline void poly_class_sync(const poly_array<0, T>& d, class_desc<T>& c) {
    c.data = static_cast<T*>(d._data);
    c.set_tag(d.type);
}

// ── The RANK (0) case of a rank-erased selector ──
//
// F2018 11.1.10: in a ``RANK (0)`` case the associate name is the SELECTOR's
// single element, and a write through it must reach the selector.  For a
// rank-erased descriptor ``scalar()`` is a ``class_desc``/``poly`` describing
// that element, and those are (pointer, tag) objects: assigning through one
// REPLACES its own pointer, so a by-value binding silently discards the
// write (measured: gap_dg_PR100040's ``that = a`` inside ``rank (0)`` left
// the caller's object unallocated, ``STOP 1``).  The descriptor's own
// ``_data``/``type`` are therefore re-read after the case runs, the same
// copy-out statement ``poly_class_sync`` makes for an association.
template<typename T>
inline void poly_rank0_sync(const class_desc<T>& c, poly_array<0, T>& d) {
    d._data = c.data;
    d.type = c.resolved_tag();
}

inline void poly_rank0_sync(const poly& e, poly_array<0>& d) {
    d._data = e.data;
    d.type = e.resolved_tag();
    d.len = e.char_len();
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
template<typename Decl = void, typename T>
inline poly_array<0, Decl> make_poly_scalar(const T& v, const poly_type* tag,
                                            size_t n = POLY_LEN_FROM_VALUE) {
    poly tmp = make_poly(v, tag, n);
    poly_array<0, Decl> p;
    const poly_type* ttag = tmp.resolved_tag();
    p.set_type(ttag,
               (ttag && ttag->category == poly_character) ? tmp.len : 0);
    p._rank = 0;
    p.owns = true;
    // TAKEOVER, not a copy: the boxed value's storage becomes the
    // descriptor's, and the temporary gives up its reference to it.
    p._data = tmp.data;
    tmp.data = nullptr;
    tmp.clear_tag();
    return p;
}


// ``p => target`` where ``p`` is a ``CLASS(*), POINTER :: p(:)`` and the
// target is an ARRAY DESIGNATOR (F2018 10.2.2): the descriptor SHARES the
// target's storage — it allocates nothing and copies nothing — and takes
// the target's shape and lower bounds.  The tag is the target's declared
// type, supplied by the lowering (the one layer that knows it), exactly as
// the scalar ``poly::bind_ptr`` receives it.
template<int N, typename T, typename A>
inline void poly_bind_ptr(poly_array<N, T>& p, const A& target,
                          const poly_type* tag,
                          size_t elen = POLY_LEN_FROM_VALUE) {
    using D = std::decay_t<A>;
    if constexpr (poly_has_assoc_base<D>::value
                  || poly_has_first_elem<D>::value) {
        p._data = const_cast<void*>(static_cast<const void*>(elem_ptr_of(target)));
        p.type = tag;
        p.len = (elen == POLY_LEN_FROM_VALUE)
            ? poly_first_elem_len(target) : elen;
        for (int d = 0; d < N; ++d) {
            p._ext[d] = elem_extent_of(target, d);
            p._lb[d] = 1;
        }
        ptrdiff_t st[f2c_max_rank] = {};
        for (int d = 0; d < N && d < f2c_max_rank; ++d) {
            st[d] = elem_stride_of(target, d);
        }
        p._set_strides(st, N);
        p.has_lower = true;
        p.owns = false;
        return;
    }
    const auto& a = poly_arr_of(target);
    p._data = const_cast<void*>(poly_data_of(a));
    p.type = tag;
    p.len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(a) : elen;
    for (int d = 0; d < N; ++d) {
        p._ext[d] = static_cast<ptrdiff_t>(a.extent(d));
        p._lb[d] = static_cast<ptrdiff_t>(a.lbound(d));
    }
    ptrdiff_t st[f2c_max_rank] = {};
    for (int d = 0; d < N && d < f2c_max_rank; ++d) {
        st[d] = elem_stride_of(a, d);
    }
    p._set_strides(st, N);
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
// An RVALUE ``arr<U, R>`` may either be a non-owning view over caller storage
// (e.g. a contiguous ``ptr_array`` slice where ``_is_view()`` is true) or an
// owning temporary materialized by a strided/computed section (where
// ``_is_view()`` is false).  Only a view can safely be aliased without copying;
// an owning temporary dies at the end of the full-expression, so ``poly_array``
// must own a copy (F2018 15.5.5.2).
template<int N, typename U, int R>
inline poly_array<N> poly_array_view(
        arr<U, R>&& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs = {},
        size_t elen = POLY_LEN_FROM_VALUE,
        std::initializer_list<ptrdiff_t> extents = {}) {
    if (!src._is_view()) {
        poly_array<N> r;
        r.assign_from(src, tag, elen);
        auto li0 = lbs.begin();
        for (int d = 0; d < N && li0 != lbs.end(); ++d) r._lb[d] = *li0++;
        auto ei0 = extents.begin();
        for (int d = 0; d < N && ei0 != extents.end(); ++d) r._ext[d] = *ei0++;
        return r;
    }
    return poly_array_view<N>(
        static_cast<const arr<U, R>&>(src), tag, lbs, elen, extents);
}

template<typename A>
inline bool _poly_can_borrow_in_place(const A& src) {
    using D = std::decay_t<A>;
    if constexpr (poly_storage_in_place<D>::value) {
        return true;
    } else if constexpr (std::is_same_v<D, fstrs_view>) {
        if (src.data() == nullptr) return false;
        const size_t el = src.size();
        if (el == 0) return true;
        const ptrdiff_t pel = static_cast<ptrdiff_t>(el);
        const int r = src.rank();
        for (int d = 0; d < r; ++d) {
            if (src.stride_bytes(d) % pel != 0) return false;
        }
        return true;
    } else if constexpr (poly_has_section_step<D>::value && poly_has_first_elem<D>::value) {
        return src.first_elem() != nullptr && src.section_rank() > 0;
    } else if constexpr (poly_has_assoc_base<D>::value && poly_has_assoc_step<D>::value) {
        if (src._arr == nullptr || !src._arr->is_allocated()) return false;
        if constexpr (std::is_same_v<typename D::value_type, fstring<0>>) {
            const ptrdiff_t es = src.assoc_elem_span();
            if (es == 0) return true;
            for (int k = 0; k < D::assoc_rank(); ++k) {
                if (src.assoc_stride_bytes(k) % es != 0) return false;
            }
            return true;
        } else {
            return src.assoc_elem_span() == static_cast<ptrdiff_t>(sizeof(typename D::value_type));
        }
    } else {
        return false;
    }
}

template<typename A>
inline bool _poly_can_borrow_compile_time(const A& src) {
    return _poly_can_borrow_in_place(src);
}

template<int N, typename A>
inline poly_array<N> poly_array_view(
        const A& src, const poly_type* tag,
        std::initializer_list<ptrdiff_t> lbs = {},
        size_t elen = POLY_LEN_FROM_VALUE,
        std::initializer_list<ptrdiff_t> extents = {}) {
    using D = std::decay_t<A>;
    constexpr bool can_borrow_type =
        poly_storage_in_place<D>::value
        || std::is_same_v<D, fstrs_view>
        || (poly_has_section_step<D>::value && poly_has_first_elem<D>::value)
        || (poly_has_assoc_base<D>::value && poly_has_assoc_step<D>::value);
    if constexpr (!can_borrow_type) {
        poly_array<N> r;
        r.assign_from(src, tag, elen);
        auto li0 = lbs.begin();
        for (int d = 0; d < N && li0 != lbs.end(); ++d) r._lb[d] = *li0++;
        auto ei0 = extents.begin();
        for (int d = 0; d < N && ei0 != extents.end(); ++d) r._ext[d] = *ei0++;
        return r;
    } else {
        if (!_poly_can_borrow_in_place(src)) {
            poly_array<N> r;
            r.assign_from(src, tag, elen);
            auto li0 = lbs.begin();
            for (int d = 0; d < N && li0 != lbs.end(); ++d) r._lb[d] = *li0++;
            auto ei0 = extents.begin();
            for (int d = 0; d < N && ei0 != extents.end(); ++d) r._ext[d] = *ei0++;
            return r;
        }
        poly_array<N> p;
        p._data = const_cast<void*>(poly_data_of(src));
        p.type = tag;
        p.len = (elen == POLY_LEN_FROM_VALUE) ? poly_first_elem_len(src)
                                              : elen;
        auto li = lbs.begin();
        auto ei = extents.begin();
        const int _src_rank = _poly_result_rank(src);
        const int nd = N > 0 ? N : _src_rank;
        if constexpr (N == 0) p._rank = nd;
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            const bool _from_src = d < _src_rank;
            p._ext[d] = (ei != extents.end()) ? *ei++
                                             : (_from_src
                                                ? elem_extent_of(src, d)
                                                : static_cast<ptrdiff_t>(1));
            p._lb[d] = (li != lbs.end()) ? *li++
                                         : (_from_src
                                            ? elem_lbound_of(src, d)
                                            : static_cast<ptrdiff_t>(1));
        }
        ptrdiff_t st[f2c_max_rank] = {};
        for (int d = 0; d < nd && d < f2c_max_rank; ++d) {
            if (d < _src_rank) {
                st[d] = elem_stride_of(src, d);
            } else {
                st[d] = (d == 0) ? 1
                                 : st[d - 1] * (p._ext[d - 1] > 0 ? p._ext[d - 1] : 1);
            }
        }
        p._set_strides(st, nd);
        p.has_lower = true;
        p.owns = false;
        return p;
    }
}

// ── Construct association (F2018 19.5.1.6) ─────────────────────
//
// In a SELECT TYPE or ASSOCIATE construct, when the selector is a
// polymorphic POINTER (or ALLOCATABLE), the associate name is associated
// with the TARGET data object designated at construct entry — never with
// the selector's own descriptor slot — and does not have the POINTER or
// ALLOCATABLE attribute.  Returning a non-owning descriptor snapshot by
// value preserves direct access/mutation through ``data`` while isolating
// the associate name from any subsequent reassociation of the selector
// (e.g. ``tp%ptr => j``).
inline poly poly_assoc(const poly& src) {
    poly r;
    r.bind_from(src);
    return r;
}

template<typename T>
inline class_desc<T> poly_assoc(const class_desc<T>& src) {
    return src;
}

template<int N, typename T>
inline poly_array<N, T> poly_assoc(const poly_array<N, T>& src) {
    poly_array<N, T> r(src);
    r.owns = false;
    return r;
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
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        return false;
    }
    return detail::poly_token_eq(tag, guard, guard_kind);
}

// ``CLASS IS (spec)``: the dynamic type is the guard's or an extension of it.
// ``guard_kind`` is the guard's KIND when it states one and 0 otherwise —
// the same rule ``poly_type_is`` uses (F2018 11.1.3.3: an un-kinded spec
// matches any kind), which is why the two predicates take the same argument
// list.
inline bool poly_class_is(const poly& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p.data == nullptr) return false;
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        return false;
    }
    if (tag->category != guard->category) return false;
    if (tag->category != poly_derived) {
        // An intrinsic type extends nothing: CLASS IS is the same answer as
        // TYPE IS for it.
        return detail::poly_token_eq(tag, guard, guard_kind);
    }
    for (const poly_type* t = tag; t != nullptr; t = t->extends) {
        if (t == guard) return true;
    }
    return false;
}

// The array forms: the tag is the whole array's dynamic type and the rank is
// a static fact, so a RANK guard is answered by the declaration and only the
// type part is asked here.
template<int N, typename T>
inline bool poly_type_is(const poly_array<N, T>& p, const poly_type* guard,
                         int guard_kind) {
    if (p._data == nullptr) return false;
    const poly_type* tag = resolve_poly_tag(p.type);
    if (tag == nullptr) {
        if (p.type != nullptr) poly_abort_foreign_tag();
        return false;
    }
    return detail::poly_token_eq(tag, guard, guard_kind);
}

template<int N, typename T>
inline bool poly_class_is(const poly_array<N, T>& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p._data == nullptr) return false;
    const poly_type* tag = resolve_poly_tag(p.type);
    if (tag == nullptr) {
        if (p.type != nullptr) poly_abort_foreign_tag();
        return false;
    }
    if (tag->category != guard->category) return false;
    if (tag->category != poly_derived) {
        return detail::poly_token_eq(tag, guard, guard_kind);
    }
    for (const poly_type* t = tag; t != nullptr; t = t->extends) {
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
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        return false;
    }
    return detail::poly_token_eq(tag, guard, guard_kind);
}

template<typename T>
inline bool poly_class_is(const class_desc<T>& p, const poly_type* guard,
                          int guard_kind = 0) {
    if (p.data == nullptr) return false;
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        return false;
    }
    if (tag->category != guard->category) return false;
    if (tag->category != poly_derived) {
        return detail::poly_token_eq(tag, guard, guard_kind);
    }
    for (const poly_type* t = tag; t != nullptr; t = t->extends) {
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
__attribute__((always_inline, pure)) inline void* poly_binding_addr_resolved(
        const poly_type* tag, poly_binding_key key) {
    if (__builtin_expect(tag == nullptr || key.name == nullptr, 0)) return nullptr;
    if (const poly_binding_index* idx = tag->binding_index) {
        const size_t mask = idx->mask;
        const poly_binding_slot* slots = idx->slots;
        if (__builtin_expect(idx->unique_hashes, 1)) {
            for (size_t i = static_cast<size_t>(key.hash) & mask; ; i = (i + 1) & mask) {
                const poly_binding_slot& s = slots[i];
                if (s.hash == key.hash) {
                    if (__builtin_expect(s.len == key.len, 1)) return s.addr;
                }
                if (s.hash == 0) return nullptr;
            }
        }
        for (size_t i = static_cast<size_t>(key.hash) & mask; ; i = (i + 1) & mask) {
            const poly_binding_slot& s = slots[i];
            if (s.hash == 0) return nullptr;
            if (s.hash == key.hash && s.len == key.len
                    && (s.name == key.name
                        || std::memcmp(s.name, key.name, key.len) == 0)) {
                return s.addr;
            }
        }
    }
    for (const poly_type* t = tag; t != nullptr; t = t->extends) {
        for (size_t k = 0; k < t->n_bindings; ++k) {
            if (t->bindings[k].name != nullptr
                    && t->bindings[k].addr != nullptr
                    && std::strcmp(t->bindings[k].name, key.name) == 0)
                return t->bindings[k].addr;
        }
    }
    return nullptr;
}

inline void* poly_binding_addr(const poly_type* raw_tag, poly_binding_key key) {
    if (raw_tag == nullptr || key.name == nullptr) return nullptr;
    const poly_type* tag = resolve_poly_tag(raw_tag);
    if (tag == nullptr) {
        poly_abort_foreign_tag();
        return nullptr;
    }
    return poly_binding_addr_resolved(tag, key);
}

inline void* poly_binding_addr(const poly& p, poly_binding_key key) {
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        return nullptr;
    }
    return poly_binding_addr_resolved(tag, key);
}

template<int N, typename T>
inline void* poly_binding_addr(const poly_array<N, T>& p, poly_binding_key key) {
    return poly_binding_addr(p.type, key);
}

template<typename T>
__attribute__((always_inline)) inline void* poly_binding_addr(
        const class_desc<T>& p, poly_binding_key key) {
    // Monomorphic fast path: dynamic type matches declared type T (or untagged,
    // whose dynamic type IS its declared type per ``class_desc::assign_from``).
    const poly_type* decl = tag_of<T>();
#ifdef F2C_ABI_IFORT
    if (__builtin_expect(p._ifort_dyntype == nullptr
                         && (p.type_info == decl || p.type_info == nullptr), 1)) {
        return poly_binding_addr_resolved(decl, key);
    }
#else
    if (__builtin_expect(p.type_info == decl || p.type_info == nullptr
                         || (decl->native_vtab != nullptr
                             && static_cast<const void*>(p.type_info) == decl->native_vtab), 1)) {
        return poly_binding_addr_resolved(decl, key);
    }
#endif
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) {
        if (p.has_foreign_tag()) poly_abort_foreign_tag();
        tag = decl;
    }
    return poly_binding_addr_resolved(tag, key);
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
template<int N, typename T>
inline f2c_l4 associated(const poly_array<N, T>& p) {
    return p._data != nullptr ? F2C_TRUE4 : F2C_FALSE4;
}
template<int N, typename T>
inline f2c_l4 allocated(const poly_array<N, T>& p) {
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
    return static_cast<R>(p.char_len());
}

// SHAPE() / SIZE() of a polymorphic array.
template<typename R = int, int N, typename T>
inline arr<R, 1> shape(const poly_array<N, T>& a) {
    arr<R, 1> r(N);
    for (int d = 0; d < N; ++d) r(d + 1) = static_cast<R>(a._ext[d]);
    return r;
}

// RANK() of a polymorphic array.  The descriptor's own answer, not the
// template parameter: a rank-erased ``poly_array<0>`` (an assumed-rank
// ``class(*), dimension(..)`` dummy) states the ACTUAL's rank, which only the
// object knows.  Stated here beside ``shape``/``size`` because it is one of
// the same family of inquiries over this descriptor.
template<int N, typename T>
inline int rank(const poly_array<N, T>& a) { return a.rank(); }

template<typename R = f2c_i4, int N, typename T>
inline R size(const poly_array<N, T>& a, int dim = 0) {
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
    const poly_type* tag = p.resolved_tag();
    if (tag == nullptr) return 0;
    return tag->category == poly_character ? p.len : tag->size;
}

inline f2c_i8 storage_size(const poly& p) {
    return static_cast<f2c_i8>(size_of(p)) * 8;
}

template<int N, typename T>
inline size_t size_of(const poly_array<N, T>& a) {
    return a.bytes();
}

// ── SAME_TYPE_AS over a polymorphic operand (F2018 16.9.165) ──
//
// "Dynamic type equality test": the answer compares the operands' DYNAMIC
// types, and 16.9.165 NOTE 1 fixes the one case this runtime has to reason
// about — "the dynamic type of a disassociated pointer or unallocated
// allocatable variable is its declared type".  So every operand denotes a
// type token whether or not it currently holds a value, and the test is an
// identity comparison of those tokens (the tags are one static object per
// type, so pointer equality IS type equality).
//
// This is the same authority ``allocated``/``associated`` read: the
// descriptor's own recorded tag, never a re-derivation from the C++ types
// at the call site.  The overloads in ``intrinsics.h`` answer for the
// NON-polymorphic spellings, where the declared type is necessarily the
// dynamic type; a ``class(t)`` operand is ``class_desc`` and reaches the
// case below, which is the only one where the two can differ.

//: The type token an operand denotes.  A non-polymorphic object's dynamic
//: type is its declared type, so a derived C++ type's token is its own;
//: an INTRINSIC one has no derived tag (``poly_tag_derived`` is the derived
//: type table), which is the "no token" answer the comparison below reads.
template<typename T>
inline const poly_type* dynamic_type_token(const T&) {
    if constexpr (std::is_class_v<T>) {
        return poly_tag_derived<T>();
    } else {
        return nullptr;
    }
}

//: A ``class(t)`` descriptor: its recorded dynamic type, or — holding no
//: value — its DECLARED type (16.9.165 NOTE 1).
template<typename T>
inline const poly_type* dynamic_type_token(const class_desc<T>& p) {
    const poly_type* rtag = p.resolved_tag();
    return rtag != nullptr ? rtag : tag_of<T>();
}

template<int N, typename T>
inline const poly_type* dynamic_type_token(const poly_array<N, T>& a) {
    return a.type != nullptr ? a.type : tag_of<T>();
}

inline const poly_type* dynamic_type_token(const poly& p) {
    return p.resolved_tag();
}

//: SAME_TYPE_AS where at least one operand is a ``class(t)`` descriptor.
//: More specialized than the ``(const T&, const T&)`` / ``(const A&, const
//: B&)`` pair in intrinsics.h, so it is what a polymorphic operand selects
//: — including the previously-answering-``TRUE`` case of two descriptors of
//: ONE declared type, which must now separate ``class(t)`` holding a ``t``
//: from the same descriptor holding a ``t2`` (F2018 16.9.165's own example:
//: ``ALLOCATE(P, Q); ALLOCATE(T2 :: R)`` gives ``SAME_TYPE_AS(P, R)`` false).
template<typename T, typename U>
inline f2c_l4 same_type_as(const class_desc<T>& a, const U& b) {
    const poly_type* ta = dynamic_type_token(a);
    const poly_type* tb = dynamic_type_token(b);
    if (ta == nullptr || tb == nullptr) {
        // One operand has no derived tag — an INTRINSIC value, which is
        // never the same type as a derived one.
        return f2c_l4(0);
    }
    return f2c_l4(ta == tb ? F2C_LOGICAL_TRUE_4 : 0);
}

template<typename T, typename U>
inline f2c_l4 extends_type_of(const class_desc<T>& a, const U& b) {
    const poly_type* ta = dynamic_type_token(a);
    const poly_type* tb = dynamic_type_token(b);
    if (ta == nullptr || tb == nullptr) {
        return f2c_l4(0);
    }
    for (const poly_type* t = ta; t != nullptr; t = t->extends) {
        if (t == tb) return f2c_l4(F2C_LOGICAL_TRUE_4);
    }
    return f2c_l4(0);
}

//: SAME_TYPE_AS with BOTH operands ``class(t)`` descriptors needs no overload
//: of its own here: the two ``intrinsics.h`` catch-alls are constrained to
//: EXCLUDE ``class_desc``, so this one is the only viable candidate for a
//: descriptor pair.  (An extra ``(const class_desc<T>&, const class_desc<U>&)``
//: does NOT resolve the ambiguity: partial ordering deduces ``(T&, T&)``'s
//: single ``T`` from two DIFFERENT ``class_desc`` arguments and fails, so
//: neither candidate is more specialized.  Measured on a four-line probe.)

// A FINITE polymorphic (``class(t)``) entity's designated object — the same
// question ``target_object`` answers for a ``scalar_ptr``, and the same
// answer: a dummy that is not itself a descriptor associates with the
// TARGET, so the descriptor hands over word 0.
template<typename T>
inline void* target_object(const class_desc<T>& p) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(p.data)));
}

} // namespace f2c
