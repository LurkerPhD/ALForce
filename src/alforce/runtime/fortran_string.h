// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran String Type
//
// Fortran CHARACTER differs from C strings in fundamental ways:
//   1. Fixed-length: CHARACTER*10 always occupies 10 bytes
//   2. Space-padded: unused positions are filled with ' '
//   3. Hidden length argument: passed as extra parameter in calls
//   4. 1-based indexing for substrings: s(1:5)
//
// fstring<N> implements Fortran semantics in C++.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
#include <algorithm>
#include <cstdio>
#include <cctype>
#include <ctime>
#include <chrono>
#include <type_traits>
#if defined(__unix__) || defined(__APPLE__)
#include <sys/wait.h>
#endif
#include "f2c_null.h"

namespace f2c {

template<typename T, std::enable_if_t<std::is_integral_v<T>, int> = 0>
inline constexpr size_t _clamp_char_len(T n) {
    if constexpr (std::is_signed_v<T>) {
        return n > 0 ? static_cast<size_t>(n) : size_t(0);
    } else {
        return static_cast<size_t>(n);
    }
}

// ── Fortran space-padded CHARACTER comparison core ──
// Compares two length-delimited buffers, padding the shorter operand
// with spaces to the longer length (Fortran CHARACTER semantics).
inline int fortran_str_compare(const char* a, size_t alen,
                               const char* b, size_t blen) {
    size_t maxlen = alen > blen ? alen : blen;
    for (size_t i = 0; i < maxlen; i++) {
        unsigned char ca = (i < alen) ? static_cast<unsigned char>(a[i]) : ' ';
        unsigned char cb = (i < blen) ? static_cast<unsigned char>(b[i]) : ' ';
        if (ca != cb) return (ca < cb) ? -1 : 1;
    }
    return 0;
}

// Convert the emitted brace notation to 1-based (lo, hi).  EVERY value in
// the braces is a REAL bound, including a negative one.  An ELIDED upper
// bound is not a value and must never be spelled as one: no int is outside
// the set of legal bounds, so no in-band marker is safe.  The emitter
// resolves ``s(3:)`` to the owner's own ``len()`` instead (see
// CppSubstringRef.render), and a bound below 1 therefore means exactly what
// Fortran says — the substring is the empty one (``hi < lo``).  The old
// ``-1 == to the end`` convention made ``c(:-1)``, a zero-length substring,
// read as the whole string.  Shared by every string class's ``operator()``,
// which exists once per class only because a braced-init-list is not
// deduced (the same reason arr writes out one overload per arity).
inline void substr_bounds(std::initializer_list<int> il, size_t cap,
                          size_t& lo, size_t& hi, bool clamp_hi = true) {
    auto it = il.begin();
    if (il.size() == 0) { lo = 1; hi = 0; return; }          // s() → empty
    lo = (size_t)(it[0] < 1 ? 1 : it[0]);
    int h = (il.size() >= 2) ? it[1] : it[0];
    // 0 and any negative value are REAL bounds: s(1:0) and s(1:-1) are
    // empty, not "to the end" — the cap clamp below must not revive them.
    hi = (h < 0) ? 0 : (size_t)h;
    if (clamp_hi && hi > cap) hi = cap;
    if (hi < lo) hi = lo - 1;                                 // empty
}

// ── Substring view: the Fortran section notation ``s(lo:hi)`` ──
// One class serves every string type that exposes data()/len(): the emitted
// business code writes the section the way Fortran writes it, and the SAME
// object is both readable (``s(1:3) == 'abc'``) and writable
// (``s(1:3) = 'abc'``), because Fortran's notation does not distinguish.
// Owner is possibly const (a read through a const string).
//
// Semantics copied from the write_substr/substr members it replaces:
//   read  — a window of the owner's storage, length hi-lo+1, space-padded
//           by the comparison helpers (Fortran CHARACTER rules);
//   write — at most (hi-lo+1) chars, the remainder of the range BLANKED
//           (not left alone) — that is what Fortran's substring assignment
//           does, and what the old write_substr did.
template<size_t N> class fstring;   // forward: the proxy's assignment overloads
// ── Forward declaration of fstring_view (defined after fstring<N>) ──
class fstring_view;
// fstring_dyn is defined after fstring_view; fstring_view declares an
// assignment operator taking it (a local automatic-length CHARACTER
// variable writing into an assumed-length CHARACTER array element).
class fstring_dyn;
// The ALLOCATABLE deferred-length CHARACTER descriptor, defined below;
// fstring_view declares the pointer-association overload taking it.
class fortran_char;
// The COMMON-block binding wrapper (defined in common.h, which includes this
// header).  A CHARACTER member of a COMMON block is bound as
// ``common_ref<fstring<M>>``, and assigning one to a differently-sized
// fstring — ``save(ii) = spill``, long into short, which Fortran truncates —
// needs an assignment operator on fstring.  It cannot be DEFINED here
// (common_ref is completed only after this header), so it is declared here
// and defined in common.h; a forward declaration is enough to name it.
template<typename T> struct common_ref;

// ── Space-padded comparison of two CHARACTER VALUES ─────────────
// F2018 10.1.5.2.1: CHARACTER operands compare at the longer of the two
// lengths, the shorter one padded with blanks.  ``std::string``'s own
// operators do not pad, and ``f2c::trim`` RETURNS a ``std::string`` — so the
// historical ``s(1:3) == trim(t)`` compared a padded substring against an
// unpadded value and reported inequality where Fortran says EQUAL (measured:
// gap_dg_associate_27).  One free function states the rule; every operand
// shape this runtime has reaches it through the overloads below, which are
// a partition on ``_sptr``/``_slen`` (the pair the intrinsic family already
// uses to say "this is a CHARACTER value").
inline bool _str_eq(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) == 0;
}
inline bool _str_ne(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) != 0;
}
inline bool _str_lt(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) < 0;
}
inline bool _str_le(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) <= 0;
}
inline bool _str_gt(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) > 0;
}
inline bool _str_ge(const char* a, size_t alen, const char* b, size_t blen) {
    return fortran_str_compare(a, alen, b, blen) >= 0;
}

template<typename S>
class substr_proxy {
public:
    using owner = std::remove_const_t<S>;
    substr_proxy(S& o, size_t lo, size_t hi) : _o(&o), _lo(lo), _hi(hi) {}
    // A proxy from an array element's `arr(i)` is built the same way.

    size_t size() const { return _hi >= _lo ? _hi - _lo + 1 : 0; }
    size_t len() const { return size(); }
    const char* data() const { return _o->data() + (_lo ? _lo - 1 : 0); }
    // Writable window — what a READ into a substring writes through.  Every
    // other string class in this header pairs the const and non-const
    // spellings; this one had only the const, so the read path could not
    // form its target (``read(10) str(1:n)``).  The const_cast is the same
    // one write() below performs: the proxy names part of a mutable owner.
    char* data() { return const_cast<char*>(_o->data()) + (_lo ? _lo - 1 : 0); }
    size_t capacity() const { return size(); }
    // Fortran CHARACTER surface: a section IS a CHARACTER of length
    // ``size()``, and I/O needs both spellings.  ``capacity`` is the one
    // the write path reads under an A edit descriptor (write.h's is_fstring
    // branch), so a section can share that branch instead of falling
    // through to the ``%s`` default — which passes the PROXY to printf and
    // makes it read the object's own bytes as a C string (SIGSEGV; caught
    // by ``inquire``/``len_trim``).

    // The window as a string (reads a value, allocates nothing for <=15 chars).
    //
    // The ``data()`` guard is the one the sibling overloads in this header
    // already carry: a DEALLOCATEd ALLOCATABLE keeps its old ``len_`` while
    // ``data()`` goes null, so the window still reports its Fortran width
    // while having no storage behind it.  ``std::string(nullptr, n)`` is a
    // length_error, so materializing such a window — here, or through the
    // concatenation/index paths that share this function — aborted the
    // program instead of yielding the empty value a zero-length window means.
    // (Referencing an unallocated ALLOCATABLE is not conforming Fortran, but
    // the rest of this file answers empty for that state, and a hard abort is
    // never the better answer.)
    std::string str() const {
        const char* p = data();
        return p ? std::string(p, size()) : std::string();
    }
    operator std::string() const { return str(); }

    substr_proxy operator()(std::initializer_list<int> il) {
        int lo = 1, hi = -1;
        auto it = il.begin();
        if (it != il.end()) lo = *it++;
        if (it != il.end()) hi = *it++;
        else hi = lo;
        size_t abs_lo = (_lo ? _lo : 1) + (lo > 0 ? static_cast<size_t>(lo - 1) : 0);
        size_t abs_hi = hi < 0 ? _hi : (_lo ? _lo : 1) + (hi > 0 ? static_cast<size_t>(hi - 1) : 0);
        if (abs_hi > _hi) abs_hi = _hi;
        return substr_proxy(*_o, abs_lo, abs_hi);
    }

    // ── Assignment (the Fortran substring write) ──
    substr_proxy& operator=(const char* s) {
        write(s, s ? std::strlen(s) : 0);
        return *this;
    }
    substr_proxy& operator=(const std::string& s) { write(s.data(), s.size()); return *this; }
    template<size_t M>
    substr_proxy& operator=(const fstring<M>& s) { write(s.data(), s.len()); return *this; }
    substr_proxy& operator=(char c) {
        if (size() == 0) return *this;
        char* d = const_cast<char*>(_o->data()) + (_lo ? _lo - 1 : 0);
        std::memset(d, ' ', size());
        d[0] = c;
        return *this;
    }
    substr_proxy& operator=(const substr_proxy& s) {
        if (this == &s) return *this;
        write(s.data(), s.size());
        return *this;
    }
    // A window over a DIFFERENT owner type: ``a(j:j) = p(k:k)`` where ``p``
    // is a CHARACTER pointer (a view) and ``a`` a value.  The statement is
    // one substring assignment regardless of how each side's storage is
    // spelled, so the source's bytes are copied, not its proxy.
    template<typename S2>
    substr_proxy& operator=(const substr_proxy<S2>& s) {
        write(s.data(), s.size());
        return *this;
    }

    // ── Comparison (Fortran space-padded CHARACTER rules) ──
    friend bool operator==(const substr_proxy& p, const char* s) {
        return s && fortran_str_compare(p.data(), p.size(), s, std::strlen(s)) == 0;
    }
    friend bool operator==(const char* s, const substr_proxy& p) { return p == s; }
    friend bool operator!=(const substr_proxy& p, const char* s) { return !(p == s); }
    friend bool operator!=(const char* s, const substr_proxy& p) { return !(p == s); }
    friend bool operator==(const substr_proxy& p, const std::string& s) {
        return fortran_str_compare(p.data(), p.size(), s.data(), s.size()) == 0;
    }
    friend bool operator==(const std::string& s, const substr_proxy& p) { return p == s; }
    friend bool operator!=(const substr_proxy& p, const std::string& s) { return !(p == s); }
    friend bool operator!=(const std::string& s, const substr_proxy& p) { return !(p == s); }
    template<size_t M>
    friend bool operator==(const substr_proxy& p, const fstring<M>& s) {
        return fortran_str_compare(p.data(), p.size(), s.data(), s.len()) == 0;
    }
    template<size_t M>
    friend bool operator==(const fstring<M>& s, const substr_proxy& p) { return p == s; }
    template<size_t M>
    friend bool operator!=(const substr_proxy& p, const fstring<M>& s) { return !(p == s); }
    template<size_t M>
    friend bool operator!=(const fstring<M>& s, const substr_proxy& p) { return !(p == s); }
    friend bool operator<(const substr_proxy& p, const char* s) {
        return fortran_str_compare(p.data(), p.size(), s, std::strlen(s)) < 0;
    }
    friend bool operator>(const substr_proxy& p, const char* s) {
        return fortran_str_compare(p.data(), p.size(), s, std::strlen(s)) > 0;
    }
    friend bool operator<=(const substr_proxy& p, const char* s) {
        return fortran_str_compare(p.data(), p.size(), s, std::strlen(s)) <= 0;
    }
    friend bool operator>=(const substr_proxy& p, const char* s) {
        return fortran_str_compare(p.data(), p.size(), s, std::strlen(s)) >= 0;
    }
    // Two substrings compared to each other (s(1:3) == t(2:4)).  The owner
    // type is matched by a DETECTOR, not by ``owner``: a section of a
    // CHARACTER(80) and one of an assumed-length CHARACTER are different
    // ``substr_proxy<S>`` instantiations, and the source compares them
    // freely (``tcard(1:4) /= card(1:4)``) — keying on the same S would leave
    // that case with no viable overload, and pairing an S-specific overload
    // with the generic one makes the same-owner case ambiguous.
    template<typename Q>
    friend bool operator==(const substr_proxy& p, const substr_proxy<Q>& q) {
        return fortran_str_compare(p.data(), p.size(), q.data(), q.size()) == 0;
    }
    template<typename Q>
    friend bool operator!=(const substr_proxy& p, const substr_proxy<Q>& q) { return !(p == q); }
    // A single character: Fortran compares it space-padded, so ``card(i:i)
    // == ACHAR(9)`` is true only when the one-character window IS that
    // character.  fstring_view::operator() yields a char for exactly this
    // comparison (see the note there), so the proxy must accept one.
    friend bool operator==(const substr_proxy& p, char c) {
        return p.size() >= 1 && fortran_str_compare(p.data(), p.size(), &c, 1) == 0;
    }
    friend bool operator==(char c, const substr_proxy& p) { return p == c; }
    friend bool operator!=(const substr_proxy& p, char c) { return !(p == c); }
    friend bool operator!=(char c, const substr_proxy& p) { return !(p == c); }

    // Declared here, defined after fstring_view (which is declared below):
    // the proxy writes through to any Fortran string owner.
    substr_proxy& operator=(const fstring_view& s);

    // The window as a std::string — the shape concatenation works on, and
    // what this class's predecessor (std::string substr) already produced.
    static std::string join(const substr_proxy& a, const substr_proxy& b) {
        return a.str() + b.str();
    }

private:
    void write(const char* src, size_t n) {
        size_t r = size();
        if (r == 0) return;
        char* d = const_cast<char*>(_o->data()) + (_lo ? _lo - 1 : 0);
        size_t copy = n < r ? n : r;
        if (copy) std::memmove(d, src, copy);
        if (copy < r) std::memset(d + copy, ' ', r - copy);
    }
    S* _o;
    size_t _lo, _hi;
};

// ── Fixed-length Fortran string ────────────────────────────────

template<size_t N>
class fstring {
public:
    // ── Constructors ──
    //
    // These are `constexpr` as far as the language allows.  The reason is
    // code generation, not style: a function-local `static f2c::fstring<N>`
    // whose initializer is NOT a constant expression needs a thread-safe
    // initialization guard — GCC emits a guard variable plus a
    // `__cxa_guard_acquire` check on EVERY function entry, and cannot fold
    // the object away.  Making the initializer a constant expression makes
    // the declaration a static initialization, so the guard disappears and
    // the value folds to an immediate:
    //
    //   static f2c::fstring<1> cr13 = static_cast<char>(13);
    //   guard version:  movzbl guard,%eax; test; je slow; movzbl cr13,%eax
    //   constexpr:      mov $0xd,%eax
    //
    // Fortran CHARACTER objects are frequently SAVE'd and assigned a
    // literal, which is exactly this shape (measured on MYSTRAN: 68 sites
    // initialised from a char, 56 from a string literal).
    //
    // `fstring(const std::string&)` stays non-constexpr — std::string is not
    // usable in constant expressions in C++17 — which is fine: a type is
    // literal as long as ONE constructor is constexpr.

    constexpr fstring() : data_{} {
        // Zero-filled: Fortran does not initialize CHARACTER variables, and
        // zeros match its typical behavior (space-padding is applied on
        // every assignment, not at declaration).
        for (size_t i = 0; i < N; ++i) data_[i] = 0;
    }

    // A POINTER to characters, length found by the terminator scan below.
    // A TEMPLATE (rather than a plain ``const char*`` parameter) so that an
    // actual ARRAY of characters — a string literal — prefers the
    // array-reference constructor that follows: partial ordering picks the
    // more specialized ``const char(&)[M]`` there, while a non-template
    // ``const char*`` would beat it outright on the non-template tie-break.
    template<typename P, std::enable_if_t<std::is_same_v<P, const char*> || std::is_same_v<P, char*>, int> = 0>
    constexpr fstring(const P& s) : data_{} {
        for (size_t i = 0; i < N; ++i) data_[i] = ' ';
        if (s) {
            size_t len = 0;
            while (s[len]) ++len;
            size_t copy = len < N ? len : N;
            for (size_t i = 0; i < copy; ++i) data_[i] = s[i];
        }
    }

    // A Fortran CHARACTER LITERAL — the length is the literal's own, never
    // what a terminator scan finds.  A literal may contain a NUL character
    // (``achar(0)//achar(0)``), and the ``const char*`` constructor above
    // measures with ``strlen``, so such a literal was read as EMPTY and the
    // whole value became blanks (measured: gap_dg_maxval_char_1's
    // ``character(len=5), parameter :: all_zero = achar(0)//...`` answered
    // five spaces).  The array-reference parameter carries the count in its
    // own bound, which is exactly what Fortran's literal knows and C's
    // string does not; it is also what the generated spelling
    // ``f2c::fstring<5> x = "..."`` binds to, since binding a reference to
    // the array beats decaying it to a pointer.
    template<size_t M>
    constexpr fstring(const char (&s)[M]) : data_{} {
        for (size_t i = 0; i < N; ++i) data_[i] = ' ';
        const size_t len = M ? M - 1 : 0;   // M includes the terminator
        const size_t copy = len < N ? len : N;
        for (size_t i = 0; i < copy; ++i) data_[i] = s[i];
    }

    fstring(const std::string& s) {
        std::memset(data_, ' ', N);
        size_t copy = s.size() < N ? s.size() : N;
        std::memcpy(data_, s.data(), copy);
    }

    // Construct from a CHARACTER pointer's (address, length) value — the
    // actual of a call whose argument is a pointer's target.  Fortran copies
    // the target's bytes and pads/truncates to this object's length
    // (F2018 10.2.1.3), exactly like the std::string form above.  Declared
    // here, defined after ``fstring_view`` (which is completed later).
    fstring(const fstring_view& v);

    // The same conversion for a DEFERRED-length CHARACTER value: a
    // character value has no length rules of its own, so converting one
    // into a character object of length N is the assignment rule — pad with
    // blanks or truncate (F2018 10.2.1.3) — exactly like the fixed-length
    // and view forms above.  Without it the conversion fell to
    // ``operator const char*``, which measures with ``strlen`` and therefore
    // neither pads to N nor keeps a value holding an interior NUL.  Declared
    // here because ``fstring_dyn`` is completed later.
    fstring(const fstring_dyn& v);

    // A SECTION of another CHARACTER (``x(2)(99:1)``) as a VALUE — the
    // constructor whose absence made ``fstring<N> y = <section>`` unbuildable
    // (see the definition below, after ``substr_proxy``).
    template<typename S>
    fstring(const substr_proxy<S>& p);
    template<typename S>
    fstring& operator=(const substr_proxy<S>& p);

    // Construct from a differently-sized fstring: Fortran's CHARACTER
    // assignment rule — pad with blanks or truncate (F2018 10.2.1.3).
    // This is what a CHARACTER array constructor's stated type-spec applies
    // to EVERY ac-value (F2018 7.4.4.2: "the values are converted to the
    // declared type and type parameters"), and it is the same rule the
    // assignment operator below implements — one object instead of two.
    // Without it a conversion the standard defines had no constructor, so
    // ``[character(len=ii) :: cten, ctwenty]`` produced a container whose
    // element type the ac-values could not convert to
    // (measured: gap_dg_char_length_21).
    template<size_t M>
    fstring(const fstring<M>& other) : data_{} {
        for (size_t i = 0; i < N; ++i) data_[i] = ' ';
        const size_t copy = M < N ? M : N;
        for (size_t i = 0; i < copy; ++i) data_[i] = other.data()[i];
    }

    // Single-char constructor: fstring<1> x = 'a';
    // (Fortran CHARACTER literal 'a' is a length-1 string, not a char)
    constexpr fstring(char c) : data_{} {
        for (size_t i = 0; i < N; ++i) data_[i] = ' ';
        data_[0] = c;
    }

    // ── Capacity ──

    static constexpr size_t capacity() { return N; }

    // size() — declared length (same as capacity, for STL compatibility)
    size_t size() const { return N; }

    // LEN() — declared length (always N)
    size_t len() const { return N; }

    // LEN_TRIM() — length without trailing spaces
    size_t len_trim() const {
        size_t i = N;
        while (i > 0 && data_[i-1] == ' ') i--;
        return i;
    }

    // ── Element access ──

    // 1-based indexing (Fortran convention)
    char& operator()(size_t i) {
        // i is 1-based
        return data_[i - 1];
    }

    char operator()(size_t i) const {
        return data_[i - 1];
    }

    char& at(size_t i) { return (*this)(i); }
    char  at(size_t i) const { return (*this)(i); }

    // ── Section notation: s({lo, hi}) — the Fortran s(lo:hi) ──
    // Readable and writable through the same proxy, exactly as in Fortran.
    // One overload per class because a braced-init-list is not deduced.
    substr_proxy<fstring<N>> operator()(std::initializer_list<int> il) {
        size_t lo, hi; substr_bounds(il, N, lo, hi);
        return substr_proxy<fstring<N>>(*this, lo, hi);
    }
    substr_proxy<const fstring<N>> operator()(std::initializer_list<int> il) const {
        size_t lo, hi; substr_bounds(il, N, lo, hi);
        return substr_proxy<const fstring<N>>(*this, lo, hi);
    }

    // ── Substring: s(i:j) ──
    // Returns as std::string for convenience (Fortran substring is a value)

    std::string substr(size_t i, size_t j) const {
        // i, j are 1-based, inclusive
        if (i < 1) i = 1;
        if (j > N) j = N;
        if (i > j) return "";
        size_t start = i - 1;
        size_t count = j - i + 1;
        return std::string(data_ + start, count);
    }

    // s(i:) — from i to end
    std::string substr_from(size_t i) const {
        return substr(i, N);
    }

    // ── TRIM() — returns trimmed copy ──
    fstring<N> trim() const {
        fstring<N> result;
        size_t lt = len_trim();
        std::memcpy(result.data_, data_, lt);
        std::memset(result.data_ + lt, ' ', N - lt);
        return result;
    }

    // ── Concatenation: s1 // s2 ──

    template<size_t M>
    fstring<N + M> operator+(const fstring<M>& other) const {
        fstring<N + M> result;
        std::memcpy(result.data(), this->data(), N);
        std::memcpy(result.data() + N, other.data(), M);
        return result;
    }

    // fstring + const char* (Fortran: preserves all N bytes including padding)
    friend std::string operator+(const fstring& a, const char* b) {
        std::string result(a.data(), N);
        result += b;
        return result;
    }

    // const char* + fstring (Fortran: preserves all N bytes including padding)
    friend std::string operator+(const char* a, const fstring& b) {
        std::string result(a);
        result.append(b.data(), N);
        return result;
    }

    // char + fstring (not pointer arithmetic!)
    friend std::string operator+(char a, const fstring& b) {
        std::string result(1, a);
        result.append(b.data(), N);
        return result;
    }

    // fstring + char
    std::string operator+(char b) const {
        std::string result(data_, N);
        result += b;
        return result;
    }

    // std::string + fstring (avoid implicit const char* conversion + strlen UB)
    friend std::string operator+(const std::string& a, const fstring& b) {
        std::string result(a);
        result.append(b.data(), N);
        return result;
    }

    // fstring + std::string
    friend std::string operator+(const fstring& a, const std::string& b) {
        std::string result(a.data(), N);
        result += b;
        return result;
    }

    // ── Assignment ──

    // Assign from single char (Fortran: CHAR variable = char_expr)
    fstring& operator=(char c) {
        std::memset(data_, ' ', N);
        data_[0] = c;
        return *this;
    }

    // Assign from fstring_view (CHARACTER*(*) parameter) — defined out-of-line below
    fstring& operator=(const fstring_view& other);

    // Assign from a DEFERRED-length CHARACTER value.  Stated explicitly so
    // this is the plain CHARACTER assignment (pad/truncate, F2018 10.2.1.3)
    // and not a contest between ``operator=(const char*)`` — which would
    // measure with ``strlen`` — and the copy assignment reached through the
    // matching constructor above, which was AMBIGUOUS for exactly that
    // reason (measured: gap_dg_string_array_constructor_4's
    // ``elem = static_cast<T>(d[i])`` in the constructor's element walk).
    fstring& operator=(const fstring_dyn& other);

    // Assign from a deferred-length CHARACTER descriptor (fortran_char and
    // its derived view adapter char_component_ref).  Without this overload,
    // C++ falls through fortran_char's implicit operator const char*() to
    // operator=(const char*), which calls std::strlen on a non-NUL-terminated
    // descriptor buffer.
    fstring& operator=(const fortran_char& other);

    fstring& operator=(const char* s) {
        std::memset(data_, ' ', N);
        if (s) {
            size_t len = std::strlen(s);
            size_t copy = len < N ? len : N;
            std::memcpy(data_, s, copy);
        }
        return *this;
    }

    fstring& operator=(const std::string& s) {
        std::memset(data_, ' ', N);
        size_t copy = s.size() < N ? s.size() : N;
        std::memcpy(data_, s.data(), copy);
        return *this;
    }

    // Implicit conversion to const char* (for passing to C functions)
    operator const char*() const { return data_; }

    // Implicit conversion to void* (for alforce void* ABI, works for const too)
    operator void*() const { return const_cast<char*>(data_); }

    // Bracket subscript (0-based, for generated code compatibility)
    char& flat_elem(size_t i) { return data_[i]; }
    const char& flat_elem(size_t i) const { return data_[i]; }

    // Assign from different-sized fstring (Fortran semantics: truncate/pad)
    template<size_t M>
    fstring& operator=(const fstring<M>& other) {
        std::memset(data_, ' ', N);
        size_t copy = M < N ? M : N;
        std::memcpy(data_, other.data(), copy);
        return *this;
    }

    // Assign from a COMMON-block CHARACTER member (``common_ref<fstring<M>>``).
    // The overload above does not cover it: deduction cannot see through
    // common_ref's conversion operator, so ``fstring<4> = common_ref<fstring<8>>``
    // finds no candidate.  Declared here, defined in common.h where common_ref
    // is complete (it is only forward-declared at this point).
    template<size_t M>
    fstring& operator=(const common_ref<fstring<M>>& other);

    // ── Substring assignment: s(lo:hi) = src ──
    // Write at most (hi-lo+1) chars from src into positions lo..hi (1-based).
    // If src is shorter than the range, the remaining positions are space-padded.

    void write_substr(size_t lo, size_t hi, const char* src) {
        if (!src) return;
        write_substr(lo, hi, src, std::strlen(src));
    }

    void write_substr(size_t lo, size_t hi, const char* src, size_t src_len) {
        if (lo < 1) lo = 1;
        if (hi > N) hi = N;
        if (lo > hi || !src) return;
        size_t range = hi - lo + 1;
        size_t copy = src_len < range ? src_len : range;
        std::memmove(data_ + (lo - 1), src, copy);
        if (copy < range) {
            std::memset(data_ + (lo - 1) + copy, ' ', range - copy);
        }
    }

    // Assign from another fstring (overwrites substring range)
    template<size_t M>
    void write_substr(size_t lo, size_t hi, const fstring<M>& other) {
        write_substr(lo, hi, other.data(), other.capacity());
    }

    // Assign a single character into a substring range
    void write_substr(size_t lo, size_t hi, char c) {
        if (lo < 1) lo = 1;
        if (hi > N) hi = N;
        if (lo > hi) return;
        std::memset(data_ + (lo - 1), ' ', hi - lo + 1);
        data_[lo - 1] = c;
    }

    // Assign a std::string into a substring range
    void write_substr(size_t lo, size_t hi, const std::string& s) {
        write_substr(lo, hi, s.data(), s.size());
    }

    // Assign from any other CHARACTER value by its own buffer — the one rule
    // every substring writer here follows (``fstring_dyn`` results reach this
    // through their ``data()``/``size()`` pair).
    template<typename S,
             typename = decltype(std::declval<const S&>().data()),
             typename = decltype(std::declval<const S&>().size()),
             std::enable_if_t<!std::is_same_v<std::decay_t<S>, fstring>,
                              int> = 0>
    void write_substr(size_t lo, size_t hi, const S& src) {
        write_substr(lo, hi, src.data(), src.size());
    }

    // Assign from fstring_view (CHARACTER*(*) parameter) — defined out-of-line below
    void write_substr(size_t lo, size_t hi, const fstring_view& other);

    // ── Comparison (Fortran lexical: LLT, LLE, LGT, LGE based on ASCII) ──

    // Static helper: compare two buffers with Fortran space-padding semantics
    // (shorter string is treated as if padded with spaces to the longer length)
    static int fortran_compare(const char* a, size_t alen,
                               const char* b, size_t blen) {
        return fortran_str_compare(a, alen, b, blen);
    }

    // Same-type comparison.  Both operands are fixed-width space-padded
    // buffers of exactly N bytes (Fortran fixed-length semantics: an embedded
    // NUL is a literal byte, not a terminator).  memcmp over the full N bytes
    // is therefore both correct AND cheaper than strncmp — g++ inlines
    // memcmp(a,b,const) into a single register compare for small N, whereas
    // strncmp always emits a libc call (glibc EVEX entry) even for N=8.  The
    // MAXREQ_OGEL counting loop over LSUB*METYPE*NELE*16 iterations ran ~7x
    // slower in C++ purely from this per-iteration strncmp call (see
    // tests/perf/perf_maxreq_char_loop.f).
    bool operator<(const fstring& other) const {
        return std::memcmp(data_, other.data_, N) < 0;
    }
    bool operator<=(const fstring& other) const {
        return std::memcmp(data_, other.data_, N) <= 0;
    }
    bool operator>(const fstring& other) const {
        return std::memcmp(data_, other.data_, N) > 0;
    }
    bool operator>=(const fstring& other) const {
        return std::memcmp(data_, other.data_, N) >= 0;
    }
    bool operator==(const fstring& other) const {
        return std::memcmp(data_, other.data_, N) == 0;
    }
    bool operator!=(const fstring& other) const {
        return !(*this == other);
    }

    // Cross-type comparison: pad shorter string with spaces (Fortran semantics)
    template<size_t M>
    bool operator<(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) < 0;
    }
    template<size_t M>
    bool operator<=(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) <= 0;
    }
    template<size_t M>
    bool operator>(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) > 0;
    }
    template<size_t M>
    bool operator>=(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) >= 0;
    }
    template<size_t M>
    bool operator==(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) == 0;
    }
    template<size_t M>
    bool operator!=(const fstring<M>& other) const {
        return fortran_compare(data_, N, other.data(), M) != 0;
    }

    // Compare with const char* (Fortran: str6 .ne. '  -123')
    // Uses space-padding semantics: the shorter side is padded with spaces
    bool operator==(const char* s) const {
        if (!s) s = "";
        return fortran_compare(data_, N, s, std::strlen(s)) == 0;
    }
    bool operator!=(const char* s) const {
        return !(*this == s);
    }
    bool operator<(const char* s) const {
        if (!s) s = "";
        return fortran_compare(data_, N, s, std::strlen(s)) < 0;
    }
    bool operator<=(const char* s) const {
        if (!s) s = "";
        return fortran_compare(data_, N, s, std::strlen(s)) <= 0;
    }
    bool operator>(const char* s) const {
        if (!s) s = "";
        return fortran_compare(data_, N, s, std::strlen(s)) > 0;
    }
    bool operator>=(const char* s) const {
        if (!s) s = "";
        return fortran_compare(data_, N, s, std::strlen(s)) >= 0;
    }

    // Compare with a std::string — TRIM/REPEAT/concatenation results, which
    // are std::string by construction.  A MEMBER operator cannot serve the
    // ``std::string op fstring`` order (the left operand's own class decides
    // the lookup), and std::string has no conversion from fstring, so the
    // comparison found no candidate at all (measured:
    // ``TRIM(s1)//'  JK' .ne. s2`` → "no match for operator!=",
    // gfortran.dg/transfer_array_intrinsic_4.f90).  Friends, both orders,
    // with the same blank-padding rule as every other CHARACTER comparison.
    friend bool operator==(const fstring& a, const std::string& b) {
        return fortran_compare(a.data_, N, b.data(), b.size()) == 0;
    }
    friend bool operator==(const std::string& a, const fstring& b) {
        return b == a;
    }
    friend bool operator!=(const fstring& a, const std::string& b) {
        return !(a == b);
    }
    friend bool operator!=(const std::string& a, const fstring& b) {
        return !(b == a);
    }

    // Compare with single char (e.g. trim(s) != ' ')
    // Treats char as a 1-char string padded to N with spaces (Fortran semantics)
    bool operator==(char c) const {
        if (data_[0] != c) return false;
        for (size_t i = 1; i < N; i++) {
            if (data_[i] != ' ') return false;
        }
        return true;
    }
    bool operator!=(char c) const {
        return !(*this == c);
    }
    bool operator<(char c) const {
        return fortran_compare(data_, N, &c, 1) < 0;
    }
    bool operator<=(char c) const {
        return fortran_compare(data_, N, &c, 1) <= 0;
    }
    bool operator>(char c) const {
        return fortran_compare(data_, N, &c, 1) > 0;
    }
    bool operator>=(char c) const {
        return fortran_compare(data_, N, &c, 1) >= 0;
    }

    // ── Conversion ──

    // to C string (null-terminated, trailing spaces removed by TRIM semantics)
    std::string to_string() const {
        return std::string(data_, len_trim());
    }

    // Raw access (for passing to printf %s etc.)
    const char* c_str() const {
        // Warning: not null-terminated if N chars are full!
        // For printf, use to_string().c_str() or ensure there's a null.
        return data_;
    }

    // Get a null-terminated copy in a provided buffer
    void c_str_copy(char* buf, size_t buf_size) const {
        size_t lt = len_trim();
        size_t copy = lt < buf_size - 1 ? lt : buf_size - 1;
        std::memcpy(buf, data_, copy);
        buf[copy] = '\0';
    }

    // ── Raw data access (for I/O and interop) ──
    const char* data() const { return data_; }
    char* data() { return data_; }

private:
    // N=0 (Fortran CHARACTER(LEN=0), e.g. the '' literal) must stay valid
    // standard C++: a zero-size member array is a GNU extension, so keep
    // one backing byte (never read — size()/len() still report 0).
    char data_[N ? N : 1];
};

// ── A SECTION as a fixed-length CHARACTER VALUE ──────────────────
// ``character(99) :: y = x(2)(99:1)``: Fortran's section is a CHARACTER
// value of its own length (F2018 9.4.2), so assigning one pads/truncates
// into the receiver exactly like any other CHARACTER assignment.  The
// proxy's own ``operator std::string`` cannot serve as that conversion:
// ``fstring<N> y = proxy`` would need TWO user-defined conversions (proxy
// → std::string → fstring<N>), which C++ forbids — the reference had no
// candidate at all (measured: gap_dg_substr_7's ``y2 = x(2)(99:1)``).
template<size_t N>
template<typename S>
fstring<N>::fstring(const substr_proxy<S>& p) {
    std::memset(data_, ' ', N);
    const size_t copy = p.size() < N ? p.size() : N;
    if (copy && p.data()) std::memcpy(data_, p.data(), copy);
}

// The same conversion as ASSIGNMENT.  Without it ``str = x(2)(99:1)`` has
// two equally good candidates — through ``substr_proxy::operator
// std::string`` into ``operator=(const std::string&)`` and through the
// constructor above into ``operator=(const fstring<M>&)`` — so the
// statement was AMBIGUOUS.  An exact-match overload states the conversion
// once, for both spellings.
//
// The value is MATERIALIZED before the destination is written, because the
// section may be a window into the destination itself: ``cval =
// cval(14:26)`` is the standard's own overlapping-substring case, and
// clearing the destination first erased the source window and assigned
// blanks (measured: string_assign_to_slice's ``copy_overlapping``).
template<size_t N>
template<typename S>
fstring<N>& fstring<N>::operator=(const substr_proxy<S>& p) {
    return *this = p.str();
}

// ── The CHARACTER element types a POINTER array measures itself by ─────
//
// ``ptr_array`` (f2c_ptr_array.h) asks two questions of its element type, and
// both are answered by the TYPE — the one place that knows how a CHARACTER
// states its width:
//
//   _ptr_elem_width<fstring<N>>   N — the width is the type's, exactly the
//                                 number ``sizeof`` gives for a packed
//                                 CHARACTER.
//   _ptr_runtime_char<fstring<0>> the zero-width marker means "a CHARACTER
//                                 whose length is a RUNTIME value" (the same
//                                 meaning ``as_char_array`` gives it over
//                                 ``fortran_array<fstring<0>, Rank, abi>``),
//                                 so a container of them stores PACKED
//                                 characters whose width its own association
//                                 records — never ``sizeof``, which is 1.
//
// Stated here, beside the types, because f2c_ptr_array.h is included before
// this header and must not speak about the string family.
template<size_t N>
struct _ptr_elem_width<fstring<N>> {
    static constexpr std::size_t value = N;
};
template<>
struct _ptr_runtime_char<fstring<0>> : std::true_type {};

// The reduction IDENTITY of a CHARACTER element — the answer to the hook
// ``array_intrinsics_v2.h`` asks through ``reduce_ident_extreme_for``.  A
// CHARACTER reduction over an EMPTY selection answers the smallest (MAXVAL)
// or largest (MINVAL) value in the collating sequence, i.e. every byte at
// 0x00 or every byte at 0xFF; ``T{}`` — what the primary template answers —
// is the all-zero one, so only MINVAL needs the other spelling.  Stated here,
// beside the type, which is the only place that knows how a CHARACTER stores
// its value.  (Measured: gap_dg_minval_parameter_1's all-masked column
// answered three zero bytes where gfortran answers 0xFF 0xFF 0xFF.)
template<size_t N>
inline fstring<N> reduce_ident_extreme_for(bool is_min, fstring<N>) {
    fstring<N> r;
    if (is_min) {
        char* p = r.data();
        for (size_t i = 0; i < N; ++i) p[i] = static_cast<char>(0xFF);
    }
    return r;
}

// The same rule for the runtime-length stores, which is the whole point of
// asking the ELEMENT TYPE: a MAXVAL/MINVAL over a zero-width selection of
// ``fstring_dyn`` elements never reaches the element operation itself, so it
// had no answer for that type at all (measured:
// gap_dg_deferred_character_37's ``maxval`` over a deferred-length
// CHARACTER array).  A zero-length dyn string is the all-zero value; MIN
// fills with 0xFF up to the width, which is 0 here.
template<typename S,
         std::enable_if_t<std::is_same_v<S, fstring_dyn>
                          || std::is_same_v<S, fortran_char>, int> = 0>
inline S reduce_ident_extreme_for(bool is_min, S) {
    S r;
    if (is_min) {
        std::string v(static_cast<size_t>(r.len()), static_cast<char>(0xFF));
        r = v;
    }
    return r;
}

// EOSHIFT's default BOUNDARY for a CHARACTER element: BLANK (F2018 16.9.71),
// i.e. the all-spaces value ``fstring``'s ``const char*`` constructor produces
// for an empty literal.  Measured on gfortran 15.2: ``eoshift(a, 1)`` over
// CHARACTER(3) leaves three blanks, not three NULs, which is what the
// value-initialized ``fstring`` holds.
template<size_t N>
inline fstring<N> eoshift_boundary_for(fstring<N>) {
    return fstring<N>("");
}

// ── fstring_view: non-owning view for CHARACTER*(*) (assumed-length) ──
//
// Used by generated code to wrap CHARACTER*(*) parameters where the
// length is not known at compile time.  Provides data() and capacity()
// so it is compatible with fstring<N> I/O traits.
//
// Unlike fstring<N>, fstring_view is mutable — it provides write operations
// that copy data back to the underlying buffer (Fortran passes all
// CHARACTER*(*) arguments by reference and they can be modified).

class fstring_view {
public:
    fstring_view() : data_(nullptr), len_(0) {}
    template<typename T, std::enable_if_t<std::is_integral_v<T>, int> = 0>
    fstring_view(char* data, T len) : data_(data), len_(_clamp_char_len(len)) {}
    template<typename T, std::enable_if_t<std::is_integral_v<T>, int> = 0>
    fstring_view(const char* data, T len) : data_(const_cast<char*>(data)), len_(_clamp_char_len(len)) {}
    // ``p => NULL()`` on a CHARACTER pointer: a disassociated pointer is a
    // null address.  LEN follows from the length type parameter (F2018
    // 7.4.4.2): a DEFERRED one is the target's, and there is no target, so
    // it is 0; a DECLARED one is the declaration's and no association —
    // absent included — can change it.
    fstring_view(const fstring_view&) = default;
    fstring_view(fstring_view&&) = default;
    fstring_view(null_ptr_t) : data_(nullptr), len_(0) {}
    fstring_view& operator=(null_ptr_t) {
        data_ = nullptr;
        if (!len_fixed_) len_ = 0;
        return *this;
    }
    fstring_view& operator=(std::nullptr_t) {
        data_ = nullptr;
        if (!len_fixed_) len_ = 0;
        return *this;
    }

    // ── Pointer association: ``p => target`` (F2018 10.2.2) ──
    // ``p`` is a deferred-length CHARACTER POINTER, so its LEN is the
    // TARGET's (7.4.4.2) and the association is a (address, length) pair —
    // never a copy.  One overload per CHARACTER container the runtime has,
    // each taking the target's OWN extent, because that is what the standard
    // says the pointer's length parameter becomes.
    void bind_to(const fstring_view& t) { data_ = const_cast<char*>(t.data()); len_ = t.len(); }
    template<size_t M>
    void bind_to(const fstring<M>& t) {
        data_ = const_cast<char*>(t.data()); len_ = M;
    }
    // The remaining containers are defined BELOW this class (fstring_dyn,
    // fortran_char); only their declarations belong here.
    void bind_to(const fstring_dyn& t);
    void bind_to(const fortran_char& t);
    void bind_to(const std::string& t) {
        data_ = t.empty() ? nullptr : const_cast<char*>(&t[0]); len_ = t.size();
    }
    // ``p => target`` where p's length is NOT deferred: F2018 7.4.4.2 makes
    // only a DEFERRED length type parameter take the target's length, so the
    // pointer keeps its own declared length (which the declaration fixed)
    // and the association replaces the ADDRESS alone.
    //
    // ``const A&`` so the target may be a call's result — ``s => foo()``
    // where ``foo`` returns the association itself (an rvalue view) is a
    // pointer-assignment statement, not an evaluation of the pointee.
    template<typename A>
    void bind_address(const A& t) { data_ = const_cast<char*>(t.data()); }
    // The declared length of a non-deferred length pointer, fixed once at
    // procedure entry (``character(len=i), pointer :: p``).  Recording that
    // the length is the DECLARATION's is what keeps a later NULLIFY from
    // clearing it: this call is emitted for exactly the non-deferred form
    // (see ``len_fixed_``), so it is also the one place the flag is set.
    void set_len(size_t n) { len_ = n; len_fixed_ = true; }
    static fstring_view fixed(size_t n) { fstring_view v; v.len_ = n; v.len_fixed_ = true; return v; }

    // ── Data access ──
    const char* data() const { return data_; }
    char* data() { return data_; }
    size_t capacity() const { return len_; }
    size_t len() const { return len_; }
    // size() — actual length (STL compatibility, mirrors fstring<N>::size())
    size_t size() const { return len_; }

    // LEN_TRIM() — length without trailing spaces
    size_t len_trim() const {
        size_t i = len_;
        while (i > 0 && data_[i-1] == ' ') i--;
        return i;
    }

    // Trim: returns a trimmed copy as fstring_view to the same buffer
    // (the trimmed length, not a new buffer)
    fstring_view trim() const {
        size_t end = len_trim();
        return fstring_view(const_cast<char*>(data_), end);
    }

    // ── Concatenation: s1 // s2 ──
    // Mirrors the fstring<N> operator+ family.  Fortran concatenation uses
    // the full declared length of each operand — for an assumed-length
    // dummy the view's len_ IS the actual argument's LEN — and the result
    // is a std::string.  The generated code mixes views with std::string
    // literals (lowering wraps CHARACTER literals in std::string(...)) and
    // with fixed-length fstring<N>/fstring<M> locals, so the std::string /
    // fstring<N> operand types are the ones the lowering emits
    // (gap_char_view_concat / gap_char_view_concat_variant).  There is no
    // const char* overload: the lowering never emits a raw pointer operand
    // (string literals are wrapped in std::string(...)), and accepting one
    // would silently bind fstring_dyn/fortran_char through their implicit
    // operator const char*() and truncate at internal NUL bytes.
    std::string operator+(const fstring_view& other) const {
        std::string result(data(), len_);
        result.append(other.data(), other.len_);
        return result;
    }

    std::string operator+(const std::string& b) const {
        std::string result(data(), len_);
        result += b;
        return result;
    }

    std::string operator+(char b) const {
        std::string result(data(), len_);
        result += b;
        return result;
    }

    // Cross-type with fixed-length fstring<M> (CHARACTER*(*) // CHARACTER*n).
    // Like the comparison family below, uses M directly rather than the
    // implicit const char* conversion (fstring<N> would bind through it and
    // strlen over non-null-terminated storage is undefined behavior).
    template<size_t M>
    std::string operator+(const fstring<M>& b) const {
        std::string result(data(), len_);
        result.append(b.data(), M);
        return result;
    }

    friend std::string operator+(const std::string& a, const fstring_view& b) {
        std::string result(a);
        result.append(b.data(), b.len());
        return result;
    }

    friend std::string operator+(char a, const fstring_view& b) {
        std::string result(1, a);
        result.append(b.data(), b.len());
        return result;
    }

    // ── Substring: s(i:j) ──
    std::string substr(size_t i, size_t j) const {
        // i, j are 1-based, inclusive
        if (i < 1) i = 1;
        if (j > len_) j = len_;
        if (i > j) return "";
        size_t start = i - 1;
        size_t count = j - i + 1;
        return std::string(data_ + start, count);
    }

    // s(i:) — from i to end
    std::string substr_from(size_t i) const {
        return substr(i, len_);
    }

    // ── Raw access ──
    std::string to_string() const {
        return std::string(data_, len_trim());
    }

    // ── Indexing (read) ──
    char operator()(size_t i) const {
        if (i < 1 || i > len_) return ' ';
        return data_[i - 1];
    }

    // ── Indexing (write) ──
    char& operator()(size_t i) {
        // i is 1-based; out-of-range writes are silently ignored
        static char dummy = ' ';
        if (i < 1 || i > len_) return dummy;
        return data_[i - 1];
    }

    // Section notation s({lo, hi}) — the Fortran s(lo:hi), read+write.
    // Do not clamp explicit upper bounds to len_: a non-owning view may wrap
    // a sequence-associated buffer whose actual extent exceeds the hidden
    // element length (e.g. CHARACTER*1 arr(N) passed to CHARACTER*(*)), and
    // gfortran/ifort emit explicit substring accesses without clamping.
    // Open upper bounds s(lo:) are already lowered to s.len() by the emitter.
    substr_proxy<fstring_view> operator()(std::initializer_list<int> il) {
        size_t lo, hi; substr_bounds(il, len_, lo, hi, false);
        return substr_proxy<fstring_view>(*this, lo, hi);
    }
    substr_proxy<const fstring_view> operator()(std::initializer_list<int> il) const {
        size_t lo, hi; substr_bounds(il, len_, lo, hi, false);
        return substr_proxy<const fstring_view>(*this, lo, hi);
    }

    // ── Bracket indexing (0-based, for assumed-size character arrays) ──
    // In CHARACTER*(*) arr(*), each element is len_ chars long.
    // flat_elem returns a mutable view of the i-th element.
    fstring_view flat_elem(size_t i) {
        char* ptr = data_ + i * len_;
        return fstring_view(ptr, len_);
    }
    fstring_view flat_elem(size_t i) const {
        const char* ptr = data_ + i * len_;
        return fstring_view(const_cast<char*>(ptr), len_);
    }

    // ── Fortran assignment: copy src into this buffer, space-padded ──

    // Core assign: copy n chars from s, pad rest with spaces
    void assign(const char* s, size_t n) {
        size_t copy = n < len_ ? n : len_;
        if (copy > 0 && s) std::memmove(data_, s, copy);
        if (copy < len_) {
            std::memset(data_ + copy, ' ', len_ - copy);
        }
    }

    // Assign from fstring_view
    fstring_view& operator=(const fstring_view& rhs) {
        assign(rhs.data_, rhs.len_);
        return *this;
    }

    // Assign from a fixed-length fstring<N> (a local automatic-length
    // CHARACTER variable writing into an assumed-length CHARACTER array
    // element, e.g. ``WORDS(NUM_WORDS) = WORD`` with both LEN=MWLEN).
    template<size_t M>
    fstring_view& operator=(const fstring<M>& rhs) {
        assign(rhs.data(), rhs.capacity());
        return *this;
    }

    template<size_t M>
    fstring_view& operator=(const common_ref<fstring<M>>& rhs);

    // Assign from fstring_dyn (a local automatic-length CHARACTER variable
    // ``CHARACTER(LEN=LEN(dummy))`` writing into an assumed-length
    // CHARACTER array element, e.g. ``CARRAY(NSIZE) = CDUM``).  Defined
    // out-of-line after fstring_dyn.
    fstring_view& operator=(const fstring_dyn& rhs);

    // Assign from char literal / single char: str = 'x'
    fstring_view& operator=(char c) {
        std::memset(data_, ' ', len_);
        if (len_ > 0) data_[0] = c;
        return *this;
    }

    // Assign from const char* (string literal): str = "xy"
    fstring_view& operator=(const char* s) {
        assign(s, std::strlen(s));
        return *this;
    }

    // Assign from std::string (substring result): str = cstr.substr(2,3)
    fstring_view& operator=(const std::string& s) {
        assign(s.data(), s.size());
        return *this;
    }

    // ── Comparison (Fortran space-padding semantics) ──
    // Same as fstring<N>: the shorter operand is padded with spaces to the
    // longer length.  Lengths of two views may differ and data_ is not
    // guaranteed space-padded, so always use fortran_str_compare.

    // Same-type comparison: fstring_view vs fstring_view
    bool operator==(const fstring_view& other) const {
        return fortran_str_compare(data_, len_, other.data_, other.len_) == 0;
    }
    bool operator!=(const fstring_view& other) const {
        return !(*this == other);
    }
    bool operator<(const fstring_view& other) const {
        return fortran_str_compare(data_, len_, other.data_, other.len_) < 0;
    }
    bool operator<=(const fstring_view& other) const {
        return fortran_str_compare(data_, len_, other.data_, other.len_) <= 0;
    }
    bool operator>(const fstring_view& other) const {
        return fortran_str_compare(data_, len_, other.data_, other.len_) > 0;
    }
    bool operator>=(const fstring_view& other) const {
        return fortran_str_compare(data_, len_, other.data_, other.len_) >= 0;
    }

    // Compare with const char* (e.g. `IF (IHDR == 'Y')` → ihdr == "Y")
    bool operator==(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_, len_, s, std::strlen(s)) == 0;
    }
    bool operator!=(const char* s) const {
        return !(*this == s);
    }
    bool operator<(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_, len_, s, std::strlen(s)) < 0;
    }
    bool operator<=(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_, len_, s, std::strlen(s)) <= 0;
    }
    bool operator>(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_, len_, s, std::strlen(s)) > 0;
    }
    bool operator>=(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_, len_, s, std::strlen(s)) >= 0;
    }

    // Cross-type comparison with fixed-length fstring<M> (Fortran:
    // CHARACTER*(*) vs CHARACTER*n).  Uses M directly — fstring<N>'s
    // implicit conversion to const char* would otherwise be selected and
    // strlen() over data_ (not null-terminated) is undefined behavior.
    template<size_t M>
    bool operator==(const fstring<M>& other) const {
        return fortran_str_compare(data_, len_, other.data(), M) == 0;
    }
    template<size_t M>
    bool operator!=(const fstring<M>& other) const {
        return !(*this == other);
    }
    template<size_t M>
    bool operator<(const fstring<M>& other) const {
        return fortran_str_compare(data_, len_, other.data(), M) < 0;
    }
    template<size_t M>
    bool operator<=(const fstring<M>& other) const {
        return fortran_str_compare(data_, len_, other.data(), M) <= 0;
    }
    template<size_t M>
    bool operator>(const fstring<M>& other) const {
        return fortran_str_compare(data_, len_, other.data(), M) > 0;
    }
    template<size_t M>
    bool operator>=(const fstring<M>& other) const {
        return fortran_str_compare(data_, len_, other.data(), M) >= 0;
    }

    // Compare with a std::string — TRIM/REPEAT/concatenation results.  Same
    // reason as fstring<N>'s pair: the ``std::string op view`` order needs a
    // free function, and no member can serve it (measured:
    // ``REPEAT(s,j) /= t`` in gfortran.dg/repeat_2.f90, where REPEAT returns
    // std::string and the assumed-length dummy is this view).
    friend bool operator==(const fstring_view& a, const std::string& b) {
        return fortran_str_compare(a.data_, a.len_, b.data(), b.size()) == 0;
    }
    friend bool operator==(const std::string& a, const fstring_view& b) {
        return b == a;
    }
    friend bool operator!=(const fstring_view& a, const std::string& b) {
        return !(a == b);
    }
    friend bool operator!=(const std::string& a, const fstring_view& b) {
        return !(b == a);
    }

    // Compare with single char (1-char string padded to len_ with spaces)
    bool operator==(char c) const {
        return fortran_str_compare(data_, len_, &c, 1) == 0;
    }
    bool operator!=(char c) const {
        return !(*this == c);
    }
    bool operator<(char c) const {
        return fortran_str_compare(data_, len_, &c, 1) < 0;
    }
    bool operator<=(char c) const {
        return fortran_str_compare(data_, len_, &c, 1) <= 0;
    }
    bool operator>(char c) const {
        return fortran_str_compare(data_, len_, &c, 1) > 0;
    }
    bool operator>=(char c) const {
        return fortran_str_compare(data_, len_, &c, 1) >= 0;
    }

    // ── Substring write: str(lo:hi) = value ──

    void write_substr(size_t lo, size_t hi, const char* s) {
        if (!s) return;
        write_substr(lo, hi, s, std::strlen(s));
    }

    // write_substr(lo, hi, "literal", len) — char literal
    // Explicit upper bounds are not clamped to len_ (same sequence-association
    // rule as operator() above: a non-owning view may alias a larger buffer).
    void write_substr(size_t lo, size_t hi, const char* s, size_t n) {
        if (lo < 1) lo = 1;
        if (lo > hi || !s) return;
        size_t start = lo - 1;
        size_t count = hi - lo + 1;
        size_t copy = n < count ? n : count;
        std::memmove(data_ + start, s, copy);
        // If source is shorter than range, remaining positions are space-padded
        if (copy < count) {
            std::memset(data_ + start + copy, ' ', count - copy);
        }
    }

    // write_substr(lo, hi, char) — single char
    void write_substr(size_t lo, size_t hi, char c) {
        if (lo < 1) lo = 1;
        if (lo > hi) return;
        size_t start = lo - 1;
        size_t count = hi - lo + 1;
        data_[start] = c;
        // Remaining positions beyond first char are space-padded
        if (count > 1) {
            std::memset(data_ + start + 1, ' ', count - 1);
        }
    }

    // write_substr(lo, hi, std::string) — from substring expression
    void write_substr(size_t lo, size_t hi, const std::string& s) {
        write_substr(lo, hi, s.data(), s.size());
    }

    // From any other CHARACTER value by its own buffer — the one rule every
    // substring writer in this header follows (``fstring``'s overload set
    // states it beside this one).  Without it an element of a
    // ``fstrs_view`` section written with an ARRAY of CHARACTER values was
    // ambiguous: ``fstring<N>`` converts to ``char`` too, so the single-char
    // overload competed with nothing else that matched.
    template<typename S,
             typename = decltype(std::declval<const S&>().data()),
             typename = decltype(std::declval<const S&>().size()),
             std::enable_if_t<!std::is_same_v<std::decay_t<S>, fstring_view>,
                              int> = 0>
    void write_substr(size_t lo, size_t hi, const S& src) {
        write_substr(lo, hi, src.data(), src.size());
    }

private:
    char* data_;
    size_t len_;
    // Storage this view ALLOCATED for itself — set only by ``resize`` and
    // released by ``deallocate``.  It trails the (address, length) pair, so
    // the bytes a native caller reads as this descriptor are unchanged.
    char* owned_ = nullptr;
    // Whether ``len_`` is the DECLARATION's length rather than the current
    // target's (F2018 7.4.4.2).  A CHARACTER pointer whose length type
    // parameter is not deferred keeps its declared length whatever it is
    // associated with — including nothing at all — while a deferred one
    // takes the target's, and is therefore 0 until it has one.  The
    // declaration lowering states which by calling ``set_len`` (it emits
    // that call only for the non-deferred form), so the flag records exactly
    // what the declaration said and no call site re-derives it.
    //
    // Without it, a nullify cleared the length too, and the next
    // ``cp = "d"`` wrote nothing (measured: gap_dg_value_optional_1's
    // ``character, pointer :: cp`` — 1 character declared, the callee then
    // read a blank because LEN had been reset to 0).
    bool len_fixed_ = false;

public:
    // ── ALLOCATE(p) / DEALLOCATE(p) on a CHARACTER POINTER ──
    // Every other association leaves ``data_`` pointing at somebody else's
    // storage (F2018 10.2.2); ALLOCATE makes the pointer the OWNER of a new
    // anonymous target, which is the one case this view has to allocate.
    // The declared LENGTH is the view's own (7.4.4.2), fixed by the
    // declaration lowering's ``set_len``, so the allocation only supplies
    // the bytes.  Defined below the class: they read the ALLOCATE
    // statement's STAT= scope state, which lives in array_v2.h.
    int resize();
    int resize(size_t n);
    // ``ALLOCATE(p)`` where *p* has the POINTER attribute.  The one rule that
    // separates this entry point from ``resize()`` is F2018 9.7.1: a POINTER's
    // re-ALLOCATE is NOT an error condition and its previous target stays
    // allocated (another pointer may still designate it), so the old bytes are
    // deliberately not released here — the same rule
    // ``scalar_ptr::resize_ptr`` and ``class_desc::resize_ptr`` state.  The
    // ALLOCATE statement chooses between the two entry points from the
    // DECLARATION's attribute, so a type that offers only ``resize`` cannot
    // serve both (`character(len=5), pointer :: c` → "no member named
    // 'resize_ptr'").
    int resize_ptr(size_t n = 0);
    // DEALLOCATE(p): release only what this pointer allocated; an
    // association to somebody else's target is left untouched (a
    // DEALLOCATE of it is not conforming).
    int deallocate();
    // An ALLOCATED view owns its bytes; an associated one does not (its
    // target may be a stack object, so answering "true" for it would make
    // DEALLOCATE free somebody else's memory).
    bool is_allocated() const { return owned_ != nullptr; }

private:
    void release_owned();
};

// ── fstrs_view — a CHARACTER array whose element length is a RUNTIME value ──
//
// ``CHARACTER(LEN=*) :: JCARD(10)`` and ``CHARACTER(LEN=MWLEN) :: WORDS(N)``
// reach the generated C++ as a flat char buffer plus a hidden per-element
// length.  This is the view bound over that pair: one 1-based
// ``operator()(i)`` per Fortran element, returning the element as a
// CHARACTER of its own length, so the generated code spells ``jcard(i)`` —
// the same subscripts the Fortran source wrote.
//
// Why this is not ``fstring_view``.  The old binding exposed the buffer as a
// bare ``fstring_view`` and reached elements through its **0-based
// ``flat_elem``**, producing ``jcard[(i) - 1]``: the ``- 1`` was index
// arithmetic the transpiler did in Python, and ``[]`` is not a subscript
// Fortran ever writes.  An element here is a whole CHARACTER, not a char,
// so the accessor must return a view — and a view-returning accessor cannot
// be the single-character ``operator()`` that ``fstring_view`` already has.
// Hence a distinct type rather than a new overload.
//
// Why the element length stays a runtime member.  ``CHARACTER(LEN=MWLEN)``
// takes its length from a dummy argument and ``CHARACTER*(*)`` from the
// caller, so the element stride is not known at compile time and cannot be a
// template parameter — that is exactly what separates this type from
// ``farrs_view``, whose extents differ but whose element stride is constant
// and therefore folds.  The two are not interchangeable and are deliberately
// not merged.
//
// ── The SHAPE is per dimension, and it is not the element length ──
// A CHARACTER array dummy has an ELEMENT LENGTH and a SHAPE, and this type
// carries both because the Fortran ABI delivers them through different
// channels:
//
//   element LENGTH  the hidden string-length argument after the data
//                   pointer — ``LEN(s)``, and what every element view is
//                   built with.  ``len()`` / ``size()`` / ``capacity()``.
//   element SHAPE   one EXTENT PER DIMENSION, as the dummy's own
//                   declaration wrote it — the array's property, never one
//                   element's.  ``extent(dim)`` / ``count()``, which is what
//                   ``SIZE(s)`` and ``SIZE(s, dim)`` ask.
//
// The old binding carried only the first, and answered BOTH questions with
// it: ``SIZE(s)`` read ``capacity()`` — the element length — so a
// ``CHARACTER(3) :: s(4)`` dummy reported 3 where gfortran reports 4, and
// there was no ``extent()`` member at all, so the shape-based array
// intrinsics (``array_like_rank1``) did not even compile.  A single element
// COUNT then replaced it, which answers ``SIZE(s)`` but not ``SIZE(s, dim)``:
// the count is the PRODUCT of the extents (F2018 16.9.168), so asking one
// dimension would report the total for every dimension — measured 6 and 6
// where gfortran gives 2 and 3 for a rank-2 dummy, which is why a rank>1
// dummy was refused outright rather than answered with a wrong number.  The
// shape therefore lives as one extent per dimension, and ``count()`` DERIVES
// the total from those extents instead of being a second number kept beside
// them.
// Trait: a CHARACTER-typed operand (fstring<N> / fstring_view / a section
// proxy) — the shapes a whole-element assignment accepts.  Declared here, just
// above its users, because substr_proxy and fstring<N> are already defined.
template<typename T> struct is_fstring_like : std::false_type {};
template<size_t N> struct is_fstring_like<fstring<N>> : std::true_type {};
template<> struct is_fstring_like<fstring_view> : std::true_type {};
template<> struct is_fstring_like<fstring_dyn> : std::true_type {};
template<typename S> struct is_fstring_like<substr_proxy<S>> : std::true_type {};
// The DEFERRED-LENGTH allocatable descriptor is a CHARACTER value as well:
// its type parameters are its runtime LENGTH and it exposes the same
// data()/size() surface (``fortran_char`` is only forward-declared here; the
// specialization is still well-formed over the incomplete type).
template<> struct is_fstring_like<fortran_char> : std::true_type {};
template<typename T>
inline constexpr bool is_fstring_like_v = is_fstring_like<T>::value;

// Mirror the same closed set into array_traits.h's scalar-character trait.
template<size_t N> struct is_f2c_char_scalar<fstring<N>> : std::true_type {};
template<> struct is_f2c_char_scalar<fstring_view> : std::true_type {};
template<> struct is_f2c_char_scalar<fstring_dyn> : std::true_type {};
template<typename S> struct is_f2c_char_scalar<substr_proxy<S>> : std::true_type {};
template<> struct is_f2c_char_scalar<fortran_char> : std::true_type {};

// ── fstrs_view's OWNING face — the operations on the caller's array ──
//
// An ALLOCATABLE assumed-length CHARACTER array dummy is BOTH things at once,
// and it has to be, because that is what the Fortran declaration says:
//
//   character(len=*), dimension(:), allocatable, intent(out) :: v
//
//   * its elements' length is a RUNTIME value (``len=*`` — the length of the
//     actual argument), which is what the view above models; and
//   * it is an ALLOCATABLE object, so ``ALLOCATE``/``DEALLOCATE``/
//     ``ALLOCATED`` inside the callee are operations on the array itself
//     (F2018 9.7.1.2 / 9.7.2: the actual argument shall be allocatable, and
//     the callee's allocation is the CALLER's object — no copy-back).
//
// The ABI slot for such a dummy is the caller's native array DESCRIPTOR
// (verified against gfortran -fdump-tree-original for the declaration above:
// ``void f (struct array01_character(kind=1) & restrict v, size_t _v)`` — a
// descriptor pointer plus the hidden ELEMENT length), so the view is bound
// over that descriptor and keeps a type-erased hand on it here.  Type-erased
// because the callee cannot name the descriptor's element type: it is the
// zero-length CHARACTER marker (``f2c::fstring<0>``), whose whole meaning is
// "a CHARACTER of a runtime length" (see ``as_char_array``), and the actual's
// own descriptor may be typed with any ``fstring<N>`` — the two are the same
// bytes (a native descriptor records the element size in its own span field,
// not in the element type).
//
// This is why ``fstrs_view`` — not a second type — has to carry a mutating
// face: no other runtime type can be "runtime-length characters" AND "an
// allocatable array object" at the same time (``fstring_dyn`` elements would
// change the element layout and lose the fixed length).  The table below is
// the ONLY thing that differs between the two views; a view with no owner
// (every non-ALLOCATABLE binding — the read-only case abi.calling emits)
// behaves exactly as before: its mutating members do nothing, and its
// read/write face adds one null test, which is all the accessors below read
// this table for.
struct fstrs_owner_ops {
    char*  (*data)(void* d);                                // descriptor's base
    size_t (*elem)(void* d);                                // element length
    size_t (*extent)(void* d, int dim);                     // one dimension
    size_t (*count)(void* d);                               // all of them
    // ALLOCATE with the element size stated (the descriptor's element type
    // carries no width — see ``fortran_array::resize_with_elem``).
    int    (*resize)(void* d, const ptrdiff_t* dims, int rank, size_t elem);
    void   (*dealloc)(void* d);
    bool   (*allocated)(const void* d);
    void   (*set_lbound)(void* d, int dim, int val);
};

class fstrs_view {
public:
    // Fortran's maximum array rank (F2018 5.4.5.2: RANK shall not exceed 15).
    static constexpr int MAX_RANK = 15;

    fstrs_view() : _p(nullptr), _elem(0), _ndim(0), _desc(nullptr), _ops(nullptr) {}
    // The rank-1 shape, which is what a flat CHARACTER array dummy's
    // declaration states and what the call sites already pass on.
    fstrs_view(char* p, size_t elem, ptrdiff_t count = 1)
        : _p(p), _elem(elem), _ndim(0), _desc(nullptr), _ops(nullptr) {
        ptrdiff_t one = count;
        _set_dims(&one, 1);
    }
    // A rank-N shape, spelled the way the Fortran declaration wrote it —
    // ``f2c::fstrs_view m(buf, len, {2, 4})``.  *lbs* are the declaration's
    // own lower bounds: ``character(len=*) :: a(3:)`` gives the dummy the
    // lower bound 3 EVEN THOUGH the actual it is associated with is 1-based
    // (F2018 8.5.3.3: an explicit lower bound in the declaration wins), and
    // LBOUND reports the dummy's.  Omitting them means "all 1".
    fstrs_view(char* p, size_t elem, std::initializer_list<ptrdiff_t> dims,
               std::initializer_list<ptrdiff_t> lbs = {})
        : fstrs_view(p, elem, dims.begin(), static_cast<int>(dims.size()),
                     lbs.begin(), static_cast<int>(lbs.size())) {}
    // The same, for a shape only known at run time — a descriptor's dim
    // entries (``as_char_array`` below) cannot be spelled as a braced list.
    fstrs_view(char* p, size_t elem, const ptrdiff_t* dims, int ndim,
               const ptrdiff_t* lbs = nullptr, int nlbs = 0)
        : _p(p), _elem(elem), _ndim(0), _desc(nullptr), _ops(nullptr) {
        _set_dims(dims, ndim);
        _set_lbs(lbs, nlbs);
    }

    // ── The read/write face ──
    // Every accessor reads LIVE state when this view OWNS a descriptor: the
    // descriptor IS the array's state, and another frame holding a view over
    // the same array — a callee the dummy was forwarded to — may have
    // REALLOCATED it (ALLOCATE in the callee is the caller's array being
    // allocated, F2018 15.5.2.4).  A cached buffer/shape here would then be a
    // freed pointer: measured, a forwarding frame's ``SIZE`` read the stale
    // zero shape and its element read followed a null ``data``.  A view with
    // no owner returns the pair it was constructed with, so the read-only
    // case is unchanged (and the null test folds away where the construction
    // is visible — see ``fstrs_owner_ops``).
    char* data() const { return _ops ? _ops->data(_desc) : _p; }
    // The element length: the value the hidden string-length argument
    // carries, and what the generated call sites already pass on.
    size_t size() const { return _ops ? _ops->elem(_desc) : _elem; }
    size_t len() const { return size(); }
    size_t capacity() const { return size(); }

    // Materialize to an owning rank-1 array of dynamic-length strings — the
    // ONE array-operand materialization hook (``arr::to_arr`` returns itself;
    // ``fortran_array::to_arr`` / ``slice_view::to_arr`` materialize), so an
    // operand-element operator (``A == B``) reaches a CHARACTER array by the
    // same route it reaches a numeric one.  Without it such a comparison had
    // NO overload at all (measured: ``arr<fstring_dyn,1> == fstrs_view``).
    // Declared here and defined out of line below, where ``fstring_dyn`` —
    // the element type — is complete.
    arr<fstring_dyn, 1> to_arr() const;

    // The SHAPE — one extent per dimension, 1-based (``extent(dim)`` is the
    // spelling ``f2c::size`` and ``array_like_rank1`` ask for, zero-based on
    // the dimension).  ``count()`` is Fortran's DIM-less ``SIZE``: the
    // PRODUCT of the extents (F2018 16.9.168), derived here so it can never
    // disagree with them.  ``capacity()`` above stays the ELEMENT LENGTH,
    // because that is what every existing call site means by it (the hidden
    // ABI length argument — see the class comment).
    size_t extent(int dim) const {
        if (_ops) return _ops->extent(_desc, dim);
        return (dim >= 0 && dim < _ndim) ? static_cast<size_t>(_dims[dim]) : 0;
    }
    // The lower bound of dimension *dim*, zero-based.  The DEFAULT is 1 —
    // F2018 8.5.3.3: an assumed-shape dummy with no explicit lower bound is
    // 1-based whatever the actual's own bounds are — and a declaration that
    // wrote one (``a(3:)``) sets it at construction.  This is the
    // bound-bearing half of the array interface (``extent`` + ``lbound``)
    // that ``f2c::lbound``/``ubound`` dispatch on; without it LBOUND of an
    // assumed-length CHARACTER array found no overload at all.
    ptrdiff_t lbound(int dim) const {
        return (dim >= 0 && dim < _ndim) ? _lbs[dim] : 1;
    }
    size_t count() const {
        if (_ops) return _ops->count(_desc);
        size_t n = 1;
        for (int k = 0; k < _ndim; ++k) n *= static_cast<size_t>(_dims[k]);
        return n;
    }
    // The association's RANK — the number of dimensions ``extent``/``lbound``
    // answer for.  A consumer copying this (buffer, element length, shape)
    // triple into another array representation needs it, and deriving it by
    // probing ``extent`` until it reads 0 would confuse a zero EXTENT with
    // the end of the shape.
    int rank() const { return _ndim; }

    // Descriptor-backed views retain the caller's byte strides, including
    // negative strides. Flat buffers and owning views compute contiguous
    // strides from their current shape and element length.
    void set_byte_strides(const ptrdiff_t* strides, int count) {
        for (int k = 0; k < count && k < MAX_RANK; ++k) _byte_strides[k] = strides[k];
        _has_byte_strides = true;
    }
    ptrdiff_t stride_bytes(int dim) const {
        if (_has_byte_strides) return _byte_strides[dim];
        ptrdiff_t stride = static_cast<ptrdiff_t>(size());
        for (int k = 0; k < dim; ++k) stride *= static_cast<ptrdiff_t>(extent(k));
        return stride;
    }
    ptrdiff_t elem_stride(int dim) const {
        return size() ? stride_bytes(dim) / static_cast<ptrdiff_t>(size()) : 0;
    }

    // The Fortran element JCARD(i) — 1-based, mutable, so ``jcard(i) = word``
    // and ``jcard(i)(1:6)`` both work through the returned view.  The
    // iteration order is Fortran's: the FIRST subscript varies fastest, so
    // the element offset is the column-major one the declaring side used.
    // The subscript is measured from the DUMMY's declared lower bound, which
    // is not always 1: ``character(len=*) :: a(3:)`` makes ``a(3)`` the first
    // element (F2018 8.5.3.3 — an explicit lower bound in the declaration is
    // the bound the body's subscripts are relative to, whatever the actual's
    // own indexing is).  Using ``i - 1`` here read one element early.
    fstring_view operator()(int i) const {
        return fstring_view(data() + (i - lbound(0)) * stride_bytes(0), size());
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2)
                 && (std::is_convertible_v<std::decay_t<I>, ptrdiff_t> && ...), int> = 0>
    fstring_view operator()(I... idx) const {
        ptrdiff_t is[] = {static_cast<ptrdiff_t>(idx)...};
        constexpr int n = static_cast<int>(sizeof...(I));
        ptrdiff_t off = 0;
        for (int d = 0; d < n; ++d)
            off += (is[d] - lbound(d)) * stride_bytes(d);
        return fstring_view(data() + off, size());
    }

    // The 0-based FLAT element accessor — the interface every array
    // representation in this runtime carries, and what the shared array
    // walks (``elem_substr``, ``write_substr_all``, ``_ws_has_flat``) ask
    // for.  The element COUNT is ``count()``: on this view ``size()`` is the
    // ELEMENT LENGTH (the hidden ABI argument).
    fstring_view flat_elem(int i) const {
        ptrdiff_t off = 0;
        ptrdiff_t remaining = i;
        for (int d = 0; d < rank(); ++d) {
            const ptrdiff_t n = static_cast<ptrdiff_t>(extent(d));
            if (n == 0) break;
            off += (remaining % n) * stride_bytes(d);
            remaining /= n;
        }
        return fstring_view(data() + off, size());
    }

    // A section of elements — the Fortran ``X(1:N) = 'ab'``, which assigns the
    // whole CHARACTER to each ELEMENT (not one character per element).
    //
    // The bounds are the caller's: a dummy of this type carries no array
    // extent (the hidden ABI length argument is the ELEMENT length), so every
    // site states the section explicitly — which is exactly what the Fortran
    // source did.  A negative upper bound therefore has nothing to resolve
    // against and yields an empty section rather than a guessed walk.
    struct section {
        static constexpr int _f2c_rank = 1;
        char* _start;
        size_t _elem;
        int _count;
        ptrdiff_t _step;
        section(char* start, size_t elem, int count, ptrdiff_t step)
            : _start(start), _elem(elem), _count(count > 0 ? count : 0), _step(step) {}
        int size() const { return _count; }
        int extent(int dim) const { return dim == 0 ? _count : 0; }
        int rank() const { return 1; }
        char* data() const { return _start; }
        ptrdiff_t elem_stride(int dim) const {
            return dim == 0 && _elem ? _step / static_cast<ptrdiff_t>(_elem) : 0;
        }
        // The element length every element of the section shares — the
        // parent's, which is what LEN of the section answers.
        size_t elem_len() const { return _elem; }
        // The 0-based FLAT element accessor: the interface every array
        // representation in this runtime carries, so the shared CHARACTER
        // walks (``elem_substr``, ``write_substr_all``) reach a section by
        // the same member they reach ``arr`` and the descriptor by.
        fstring_view flat_elem(int i) const {
            return fstring_view(_start + static_cast<ptrdiff_t>(i) * _step, _elem);
        }
        fstring_view operator()(int i) const { return flat_elem(i - 1); }
        arr<fstring_dyn, 1> to_arr() const;

        // Every element gets the same CHARACTER, space-padded to the element
        // length — Fortran's scalar broadcast over a CHARACTER array.
        section& operator=(const char* s) {
            for (int i = 0; i < _count; ++i) {
                flat_elem(i) = s;
            }
            return *this;
        }
        section& operator=(char c) {
            for (int i = 0; i < _count; ++i) {
                flat_elem(i) = c;
            }
            return *this;
        }
        section& operator=(const std::string& s) {
            for (int i = 0; i < _count; ++i) {
                flat_elem(i) = s;
            }
            return *this;
        }
        // Assign from a fixed-length CHARACTER (``fstring<N>`` / another
        // element view) — no implicit conversion to a C string, so the
        // declared length is what gets copied.
        template<typename S,
                 std::enable_if_t<is_fstring_like_v<std::decay_t<S>>, int> = 0>
        section& operator=(const S& s) {
            for (int i = 0; i < _count; ++i) {
                flat_elem(i) = s;
            }
            return *this;
        }
        // An ARRAY of CHARACTER VALUES assigned to the section: Fortran's
        // intrinsic array assignment (F2018 10.2.1.3), one element per
        // element in order, each space-padded/truncated to the ELEMENT's own
        // length.  The scalar template above answers only fstring-like
        // values, so a section destination reached through ``to_arr()``
        // (e.g. ``lhs(1:n) = transfer(...)``) had no candidate at all —
        // the mirror of ``fstrs_view::operator=`` for its array operand.
        template<typename X,
                 std::enable_if_t<_has_to_arr<std::decay_t<X>>::value, int> = 0>
        section& operator=(const X& x) {
            auto v = x.to_arr();
            const int n = static_cast<int>(size());
            const int m = static_cast<int>(v.capacity());
            const int k = n < m ? n : m;
            for (int i = 0; i < k; ++i) {
                flat_elem(i) = v.data()[i];
            }
            return *this;
        }
    };

    section operator()(std::initializer_list<int> il) const {
        int lo = 1, hi = 0, step = 1;
        auto it = il.begin();
        if (it != il.end()) lo = *it++;
        if (it != il.end()) hi = *it++;
        else hi = lo;
        if (it != il.end()) step = *it;
        // An ELIDED bound is the runtime's marker, resolved against THIS
        // view's own span — the rule every other array container in this
        // runtime states (``arr::_sec_scan``, ``ptr_array``).  Taken
        // literally it made ``x(:)`` a ZERO-extent section (INT_MIN - 1 + 1
        // elements), so a whole-array section of an assumed-length CHARACTER
        // dummy was empty (measured: gap_dg_associate_70's
        // ``associate (t => x(1:)(:))``).
        const int lower = static_cast<int>(lbound(0));
        const int upper = lower + static_cast<int>(extent(0)) - 1;
        if (lo == sec_elided) lo = step < 0 ? upper : lower;
        if (hi == sec_elided) hi = step < 0 ? lower : upper;
        const int count = section_count(lo, hi, step);
        char* start = count ? data() + (lo - lbound(0)) * stride_bytes(0) : data();
        return section(start, size(), count, stride_bytes(0) * step);
    }
    section operator()(all_bound) const { return (*this)({sec_elided, sec_elided}); }
    section operator()(upto_bound t) const { return (*this)({sec_elided, t.hi}); }
    section operator()(from_bound t) const { return (*this)({t.lo, sec_elided}); }
    fstrs_view operator()(std::initializer_list<int> il0,
                          std::initializer_list<int> il1) const {
        return _build_section_impl(std::index_sequence<0, 1>{}, il0, il1);
    }
    template<typename A,
             std::enable_if_t<_is_sec_slot<std::decay_t<A>>::value, int> = 0>
    fstrs_view operator()(std::initializer_list<int> il0, A a1) const {
        return _build_section_impl(std::index_sequence<0, 1>{}, il0, a1);
    }
    template<typename A,
             std::enable_if_t<_is_sec_slot<std::decay_t<A>>::value, int> = 0>
    fstrs_view operator()(A a0, std::initializer_list<int> il1) const {
        return _build_section_impl(std::index_sequence<0, 1>{}, a0, il1);
    }
    template<typename... A,
             std::enable_if_t<(sizeof...(A) >= 2)
                 && (_is_sec_slot<std::decay_t<A>>::value && ...)
                 && (_is_open_tag<std::decay_t<A>>::value || ...), int> = 0>
    fstrs_view operator()(A... a) const {
        return _build_section_impl(std::index_sequence_for<A...>{}, a...);
    }

    // ── Whole-array surface ──
    // Forwarded to the fstring_view over the SAME (buffer, element-length)
    // pair, which is byte-identical to the binding this type replaces: the
    // generated call sites already treat these dummies as one CHARACTER
    // ending at the buffer's end (``f2c_arg`` reads ``.data()``; the hidden
    // length argument is the element length).
    operator fstring_view() const { return fstring_view(data(), size()); }
    // An ARRAY of CHARACTER VALUES assigned to the dummy: Fortran's intrinsic
    // array assignment (F2018 10.2.1.3), one element per element in
    // column-major order, each space-padded/truncated to the ELEMENT's own
    // length (the hidden ABI length this view carries).  The scalar forward
    // below would hand the whole container to ``fstring_view``'s scalar
    // assignment, which has no such operand (measured:
    // ``x = foostring(:)(5:4+len(x))`` in gap_dg_actual_array_substr_2).
    fstrs_view(const fstrs_view&) = default;
    fstrs_view(fstrs_view&&) = default;

    template<typename X,
             std::enable_if_t<_has_to_arr<std::decay_t<X>>::value, int> = 0>
    fstrs_view& operator=(const X& x) {
        auto v = x.to_arr();
        const int n = static_cast<int>(count());
        const int m = static_cast<int>(v.capacity());
        const int k = n < m ? n : m;
        for (int i = 0; i < k; ++i) {
            fstring_view e = flat_elem(i);
            e = v.data()[i];
        }
        return *this;
    }
    template<typename X,
             std::enable_if_t<!_has_to_arr<std::decay_t<X>>::value, int> = 0>
    fstrs_view& operator=(const X& x) {
        const int n = static_cast<int>(count());
        for (int i = 0; i < n; ++i) {
            flat_elem(i) = x;
        }
        return *this;
    }
    // Assignment of one CHARACTER ARRAY to another is Fortran's intrinsic
    // assignment (F2018 10.2.1.3): characters, element by element.  Without
    // this declaration the IMPLICITLY-GENERATED copy assignment wins for two
    // views and REBINDS the object (copies its pointer and shape), so
    // ``chr2 = chr1`` between two assumed-length dummies silently left the
    // target's characters untouched (measured:
    // gap_dg_actual_array_constructor_2's ``character(*), dimension(:) ::
    // chr1, chr2`` / ``chr2 = chr1``).  Copy CONSTRUCTION is unaffected — a
    // view still copies as a view.  Defined out of line, where the element
    // type ``to_arr`` produces is complete.
    fstrs_view& operator=(const fstrs_view& x);
    // The RELATIONAL members are the SCALAR half of the one comparison rule
    // (``_cmp_scalar_ok_v``, array_v2.h): forwarding to ``fstring_view``
    // compares this view as ONE CHARACTER, which is what that half means.
    //
    // ``==``/``!=`` are NOT defined here, because for them the other half
    // exists: a CHARACTER array has its own equality (``arr<T,N> == arr<U,N>``
    // over every comparable element type, and the ``to_arr()`` family over any
    // other array type), and that half produces the LOGICAL ARRAY Fortran's
    // array comparison is (F2018 10.1.5.2.2).  As a MEMBER TEMPLATE these two
    // were the more specialized candidate and won partial ordering against
    // that family, so ``a /= b`` on two CHARACTER arrays answered a BOOL —
    // the view's first element compared as one CHARACTER — and ``ANY(a /= b)``
    // had no candidate at all (measured: `no matching function for call to
    // 'any(bool)'`, 13 stems; `any(x /= 'abc')` on an array view failed the
    // same way).  Which comparison an expression gets must not depend on which
    // side's class declares an operator.
    //
    // ``<`` keeps its member: the ARRAY relational family is gated on
    // arithmetic elements (an ordering between two CHARACTER arrays has no
    // runtime overload), so this is the only candidate for it and it is not
    // competing with an array answer.
    template<typename X>
    bool operator<(const X& x) const { return fstring_view(*this) < x; }

    // ── The owning face (ALLOCATABLE array dummy only) ──
    // Bound by ``as_alloc_char_array`` below; a view bound by
    // ``as_char_array`` (every non-ALLOCATABLE dummy) has no owner and
    // answers exactly as it did before.

    // Attach the caller's descriptor this view was built over.  ``ops`` is
    // the per-rank operation table instantiated for the descriptor's own
    // type (see ``fstrs_owner_ops_v``), so the view can ALLOCATE through a
    // descriptor whose element type it cannot name.
    void own(void* desc, const fstrs_owner_ops* ops) {
        _desc = desc;
        _ops = ops;
        // An allocatable may be resized after binding; compute its contiguous
        // strides from the live descriptor instead of the old snapshot.
        _has_byte_strides = false;
    }

    // Fortran ALLOCATE of the dummy: the storage and the shape belong to the
    // CALLER's descriptor, so the resize goes through it.  Nothing here has
    // to be re-synchronized afterwards — the accessors above read the
    // descriptor.  The element size handed over is the one the binding
    // recorded (``fstrs_view::_elem``): a ``len=*`` dummy's element length is
    // fixed by the actual argument and no ALLOCATE of its own can change it,
    // unlike a deferred-length (``len=:``) array, whose length comes from the
    // allocate's own type-spec (``resize_each``).
    template<typename... D,
             std::enable_if_t<(sizeof...(D) >= 1)
                 && (sizeof...(D) <= static_cast<size_t>(MAX_RANK)), int> = 0>
    void resize(D... ds) {
        if (!_ops) return;
        ptrdiff_t dims[sizeof...(D)] = {static_cast<ptrdiff_t>(ds)...};
        _ops->resize(_desc, dims, static_cast<int>(sizeof...(D)), _elem);
    }

    // ALLOCATE with explicit lower bounds (``ALLOCATE(v(lo:hi))``): only the
    // bound moves.
    void set_lbound(int dim, int val) {
        if (_ops) _ops->set_lbound(_desc, dim, val);
    }

    // Fortran DEALLOCATE of the dummy: release the caller's array.  The
    // descriptor's own deallocate is idempotent, so the paired
    // ``IF (ALLOCATED(v)) DEALLOCATE(v)`` idiom is safe.  Returns the
    // Fortran status the DEALLOCATE statement reports through ``STAT=``
    // (F2018 9.7.3.3): nonzero when nothing was allocated to release.
    int deallocate() {
        const bool was = is_allocated();
        if (_ops) _ops->dealloc(_desc);
        return was ? 0 : 1;
    }

    // Fortran ALLOCATED of the dummy — the descriptor's own state.
    bool is_allocated() const {
        return _ops ? _ops->allocated(_desc) : (_p != nullptr);
    }

    // The descriptor this view OWNS, or null for a view over storage it does
    // not own.  Public because a caller passing such a dummy on to another
    // assumed-shape dummy must forward the descriptor (its address IS the ABI
    // slot) — see ``char_array_desc``.
    void* abi_desc() const { return _desc; }

private:
    // Record the shape, one extent per dimension.  The extents are the
    // array's OWN, so a zero extent stays zero — ``SIZE`` of a
    // ``CHARACTER(3) :: v(0)`` dummy is 0 in Fortran, and every other array
    // type in the runtime answers ``extent()`` from the dim entry it was
    // given (``arr``, ``fortran_array``).  A NEGATIVE entry is not a shape
    // any declaration states, so it is held at 0 rather than allowed to
    // poison the product; a rank past the standard's limit, or a shape the
    // caller did not state (``ndim == 0``), leaves the view rank-1 with one
    // element — never a guessed walk over an unknown shape.
    struct _slice_dim {
        bool is_range;
        ptrdiff_t lo;
        ptrdiff_t cnt;
        ptrdiff_t step;
    };

    _slice_dim _parse_sec_slot(int d, all_bound) const {
        return {true, lbound(d), static_cast<ptrdiff_t>(extent(d)), 1};
    }
    _slice_dim _parse_sec_slot(int d, upto_bound t) const {
        const ptrdiff_t lower = lbound(d);
        const int cnt = section_count(static_cast<int>(lower), t.hi, 1);
        return {true, lower, static_cast<ptrdiff_t>(cnt), 1};
    }
    _slice_dim _parse_sec_slot(int d, from_bound t) const {
        const ptrdiff_t lower = lbound(d);
        const ptrdiff_t upper = lower + static_cast<ptrdiff_t>(extent(d)) - 1;
        const int cnt = section_count(t.lo, static_cast<int>(upper), 1);
        return {true, t.lo, static_cast<ptrdiff_t>(cnt), 1};
    }
    _slice_dim _parse_sec_slot(int d, std::initializer_list<int> il) const {
        int lo = 1, hi = 0, step = 1;
        auto it = il.begin();
        if (it != il.end()) lo = *it++;
        if (it != il.end()) hi = *it++;
        else hi = lo;
        if (it != il.end()) step = *it;
        if (step == 0) step = 1;
        const int lower = static_cast<int>(lbound(d));
        const int upper = lower + static_cast<int>(extent(d)) - 1;
        if (lo == sec_elided) lo = step < 0 ? upper : lower;
        if (hi == sec_elided) hi = step < 0 ? lower : upper;
        const int cnt = section_count(lo, hi, step);
        return {true, lo, static_cast<ptrdiff_t>(cnt), step};
    }
    template<typename I,
             std::enable_if_t<std::is_convertible_v<std::decay_t<I>, ptrdiff_t>, int> = 0>
    _slice_dim _parse_sec_slot(int, I idx) const {
        return {false, static_cast<ptrdiff_t>(idx), 1, 1};
    }

    template<size_t... Is, typename... Slots>
    fstrs_view _build_section_impl(std::index_sequence<Is...>, Slots... slots) const {
        constexpr int n = static_cast<int>(sizeof...(Slots));
        _slice_dim parsed[n] = { _parse_sec_slot(static_cast<int>(Is), slots)... };
        ptrdiff_t out_dims[MAX_RANK] = {};
        ptrdiff_t out_strides[MAX_RANK] = {};
        int out_ndim = 0;
        ptrdiff_t off = 0;
        bool nonempty = true;
        for (int k = 0; k < n; ++k) {
            off += (parsed[k].lo - lbound(k)) * stride_bytes(k);
            if (parsed[k].is_range) {
                if (parsed[k].cnt <= 0) nonempty = false;
                if (out_ndim < MAX_RANK) {
                    out_dims[out_ndim] = parsed[k].cnt;
                    out_strides[out_ndim] = stride_bytes(k) * parsed[k].step;
                    ++out_ndim;
                }
            }
        }
        char* start = nonempty ? data() + off : data();
        fstrs_view res(start, size(), out_dims, out_ndim);
        res.set_byte_strides(out_strides, out_ndim);
        return res;
    }

    void _set_lbs(const ptrdiff_t* lbs, int nlbs) {
        for (int k = 0; k < MAX_RANK; ++k) _lbs[k] = 1;
        for (int k = 0; k < nlbs && k < MAX_RANK; ++k) _lbs[k] = lbs[k];
    }

    void _set_dims(const ptrdiff_t* dims, int ndim) {
        if (ndim < 1) { _dims[0] = 1; _ndim = 1; return; }
        if (ndim > MAX_RANK) ndim = MAX_RANK;
        for (int k = 0; k < ndim; ++k)
            _dims[k] = dims[k] > 0 ? dims[k] : 0;
        _ndim = ndim;
    }

    char* _p;
    size_t _elem;
    int _ndim;
    ptrdiff_t _dims[MAX_RANK];
    ptrdiff_t _lbs[MAX_RANK] = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1};
    ptrdiff_t _byte_strides[MAX_RANK] = {};
    bool _has_byte_strides = false;
    // The owning face: the caller's descriptor and its operation table, or
    // null/null for a view over storage this object does not own.
    void* _desc;
    const fstrs_owner_ops* _ops;
};

// ── A PACKED deferred-length CHARACTER array's element ─────────────
//
// ``fortran_array<fstring<0>, Rank>`` holds ONE contiguous character
// buffer whose element width is its own descriptor's ``elem_len``
// (``_elem_span()``), so an element is the (address, length) view every
// CHARACTER operation speaks — never a stored object.  Defined here rather
// than in fortran_descriptor.h because ``fstring_view`` is completed only
// after it (the header is included first).
template <typename T, int Rank>
inline fstring_view fortran_array<T, Rank>::_marker_elem(
        ptrdiff_t flat_off) const {
    const ptrdiff_t w = this->_elem_span();
    char* p = static_cast<char*>(this->_data_ptr())
        + flat_off * w;
    return fstring_view(p, w > 0 ? static_cast<size_t>(w) : size_t(0));
}

// ── binding an fstrs_view over a native-Fortran CHARACTER descriptor ──
//
// ``character(len=*), dimension(:)`` crosses the ABI as the compiler's array
// DESCRIPTOR (verified against gfortran's -fdump-tree-original:
// ``void f (struct array01_character(kind=1) & restrict s, integer(kind=8) _s)``
// — a descriptor pointer PLUS the hidden element-length argument, for BOTH
// ``len=*`` and a constant ``len=4``).  That is a different pairing from the
// FLAT shapes, where the caller hands over the char buffer itself:
//
//   len=* :: s(4)      flat buffer + hidden ELEMENT length   (no descriptor)
//   len=* :: s(:)      descriptor  + hidden ELEMENT length
//   len=4 :: s(:)      descriptor  + hidden ELEMENT length
//   len=4 :: s(4)      flat buffer + hidden ELEMENT length
//
// (gfortran keeps the hidden length argument in every case, and for the
// descriptor forms it carries the element length there rather than in a
// fresh slot — which is why this helper takes it as an argument instead of
// reading it off the descriptor.)
//
// The SHAPE lives in the descriptor's dim entries, so it is handed on one
// extent PER DIMENSION — ``SIZE(s)`` is their product and ``SIZE(s, dim)``
// the dim-th one, both read off the same entry the descriptor declared.  The
// element LENGTH stays the ABI's.  The length is also recorded INTO the
// descriptor's element size, because a runtime-length CHARACTER element is
// exactly what that field means (see ``set_elem_len``); a descriptor left at
// ``sizeof(fstring<0>)`` would tell a native callee to stride one byte per
// element.
template <int Rank>
inline fstrs_view as_char_array(fortran_array<fstring<0>, Rank>& d,
                                size_t elem,
                                std::initializer_list<ptrdiff_t> lbs = {}) {
    ptrdiff_t extents[Rank > 0 ? Rank : 1];
    for (int k = 0; k < Rank; ++k) extents[k] = static_cast<ptrdiff_t>(d.extent(k));
    ptrdiff_t byte_strides[Rank > 0 ? Rank : 1];
    for (int k = 0; k < Rank; ++k)
        byte_strides[k] = d._stride_elems(k) * d.elem_len_bytes();
    // The buffer is the descriptor's own base pointer — not ``d.base()[0]``,
    // whose element type carries no width and whose expression is not even
    // well-formed for a wider element.
    // *lbs* are the DUMMY's declared lower bounds: an assumed-shape dummy is
    // 1-based however the actual is indexed, unless the declaration wrote a
    // bound (``a(3:)``), and LBOUND of the dummy reports the declared one
    // (F2018 8.5.3.3).  The actual's own bounds are never consulted.
    fstrs_view result(reinterpret_cast<char*>(d.base()), elem, extents, Rank,
                      lbs.begin(), static_cast<int>(lbs.size()));
    result.set_byte_strides(byte_strides, Rank);
    return result;
}

// The per-rank operation table ``fstrs_view``'s owning face needs, built over
// the descriptor type the ALLOCATABLE dummy's ABI slot carries
// (``f2c::array<f2c::fstring<0>, Rank, f2c::abi>``).  One instantiation per
// rank, statically shared, so the view stores one pointer to it rather than
// the operations themselves.
template <int Rank>
inline const fstrs_owner_ops fstrs_owner_ops_v = {
    [](void* d) -> char* {
        return reinterpret_cast<char*>(
            static_cast<fortran_array<fstring<0>, Rank>*>(d)->base());
    },
    [](void* d) -> size_t {
        return static_cast<size_t>(
            static_cast<fortran_array<fstring<0>, Rank>*>(d)->elem_len_bytes());
    },
    [](void* d, int dim) -> size_t {
        if (dim < 0 || dim >= Rank) return 0;
        auto* a = static_cast<fortran_array<fstring<0>, Rank>*>(d);
        int e = a->extent(dim);
        return e > 0 ? static_cast<size_t>(e) : 0;
    },
    [](void* d) -> size_t {
        auto* a = static_cast<fortran_array<fstring<0>, Rank>*>(d);
        ptrdiff_t n = a->size();
        return n > 0 ? static_cast<size_t>(n) : 0;
    },
    [](void* d, const ptrdiff_t* dims, int rank, size_t elem) -> int {
        return static_cast<fortran_array<fstring<0>, Rank>*>(d)
            ->resize_with_elem(dims, rank, elem);
    },
    [](void* d) {
        static_cast<fortran_array<fstring<0>, Rank>*>(d)->deallocate();
    },
    [](const void* d) -> bool {
        return allocated(*static_cast<const fortran_array<fstring<0>, Rank>*>(d))
            ? true : false;
    },
    [](void* d, int dim, int val) {
        static_cast<fortran_array<fstring<0>, Rank>*>(d)->set_lbound(dim, val);
    },
};

// ── binding an fstrs_view that OWNS the descriptor it is built over ──
//
// The ALLOCATABLE case of ``as_char_array``: same object, plus the mutating
// face (ALLOCATE / DEALLOCATE / ALLOCATED are legal on it by declaration), so
// the view keeps the descriptor — see ``fstrs_owner_ops`` for why that face
// cannot live in a separate type.  The descriptor's element length is recorded
// here before the view can be resized, so
// the ALLOCATE that the callee performs sizes its block off the lengths the
// caller's array really has.
template <int Rank>
inline fstrs_view as_alloc_char_array(fortran_array<fstring<0>, Rank>& d,
                                      size_t elem) {
    d.set_elem_len(elem);
    fstrs_view v = as_char_array(d, elem);
    v.own(&d, &fstrs_owner_ops_v<Rank>);
    return v;
}

// ── ALLOCATED intrinsic for the owning view ──
// The question is the descriptor's own ALLOCATED state (the state native
// ALLOCATE/DEALLOCATE write), never the view's cached buffer, which a
// DEALLOCATE has just cleared.
inline f2c_l4 allocated(const fstrs_view& v) {
    return f2c_l4(v.is_allocated() ? F2C_LOGICAL_TRUE_4 : 0);
}

// The array DESCRIPTOR an owning view is bound over, as the pointer an
// assumed-shape dummy's ABI slot takes.  One transfer owner so the caller of
// a forwarded ALLOCATABLE CHARACTER array dummy does not rebuild a descriptor
// from the buffer (that temporary is what the callee would then ALLOCATE, so
// the caller's array never saw the result — and the temporary's DEALLOCATE
// would free the caller's storage).  Null for a view with no owner, which is
// exactly the read-only case where rebuilding is the correct behaviour.
inline void* char_array_desc(const fstrs_view& v) { return v.abi_desc(); }

// The element-array pointer of a CHARACTER array's contiguous buffer.
//
// The descriptor's ``from_contiguous`` wants a pointer to the first ELEMENT,
// but the element's CHARACTER length is a runtime value, so the buffer is a
// flat run of characters and any pointer to its first byte is that element
// pointer (the descriptor addresses elements by the span it is given).  The
// generated code holds the buffer in whichever view the actual's declaration
// produced — ``f2c::arr<fstring<N>>`` and ``f2c::fstrs_view`` both expose
// ``data()``, a bare C array view decays to its own first element — so the
// identity is stated once here rather than at each call site.
namespace detail {
template <typename T, typename = void>
struct has_data_member : std::false_type {};
template <typename T>
struct has_data_member<T,
                       std::void_t<decltype(std::declval<const T&>().data())>>
    : std::true_type {};
// A native-Fortran descriptor (``fortran_array``) exposes ``base()`` and
// deliberately NOT ``data()`` — that absence is what keeps it out of the
// data()-unwrapping overloads (common.h's is_abi_descriptor).  It is still
// one of the views an actual's declaration produces, so the element pointer
// is read from the accessor it does have.
template <typename T, typename = void>
struct has_base_member : std::false_type {};
template <typename T>
struct has_base_member<T,
                       std::void_t<decltype(std::declval<const T&>().base())>>
    : std::true_type {};
template <typename T, typename = void>
struct has_assoc_base_member : std::false_type {};
template <typename T>
struct has_assoc_base_member<T,
                            std::void_t<decltype(std::declval<const T&>().assoc_base())>>
    : std::true_type {};
template <typename T, typename = void>
struct has_first_elem_member : std::false_type {};
template <typename T>
struct has_first_elem_member<T,
                            std::void_t<decltype(std::declval<const T&>().first_elem())>>
    : std::true_type {};
}  // namespace detail

template <typename Src>
inline fstring<0>* char_array_elems(const Src& src) {
    if constexpr (detail::has_assoc_base_member<Src>::value) {
        return reinterpret_cast<fstring<0>*>(
            const_cast<void*>(static_cast<const volatile void*>(src.assoc_base())));
    } else if constexpr (detail::has_first_elem_member<Src>::value) {
        return reinterpret_cast<fstring<0>*>(
            const_cast<void*>(static_cast<const volatile void*>(src.first_elem())));
    } else if constexpr (detail::has_data_member<Src>::value) {
        return reinterpret_cast<fstring<0>*>(
            const_cast<void*>(static_cast<const volatile void*>(src.data())));
    } else if constexpr (detail::has_base_member<Src>::value) {
        return reinterpret_cast<fstring<0>*>(
            const_cast<void*>(static_cast<const volatile void*>(src.base())));
    } else {
        return reinterpret_cast<fstring<0>*>(
            const_cast<void*>(static_cast<const volatile void*>(src)));
    }
}

// ── A CHARACTER length is NONNEGATIVE (F2018 7.4.4.2) ─────────
// A length type parameter "shall be nonnegative", and a specification
// expression evaluates to whatever integer arithmetic gives: gfortran answers
// LEN == 0 for ``character(-huge(1)) :: c`` (gap_dg_pr85520).  Every run-time
// length the lowering materializes for an automatic / deferred CHARACTER
// object passes through here, so a computed negative value can never reach a
// resize and throw std::length_error.
template<typename I>
inline size_t char_length(I v) {
    return v > I(0) ? static_cast<size_t>(v) : size_t(0);
}

// ── Deferred-length (dynamic) Fortran string ──────────────────
// CHARACTER(LEN=:), ALLOCATABLE — the length type parameter is deferred
// until the variable is allocated via
//   ALLOCATE(CHARACTER(LEN=expr) :: var)
// Fortran semantics: the length is fixed once allocated; assignment copies
// the source and pads with spaces / truncates to that length, exactly like
// a fixed-length CHARACTER of the allocated size.  Owning dynamic storage
// (unlike fstring_view, which is a non-owning view of caller storage).

class fstring_dyn {
public:
    fstring_dyn() = default;

    template<typename T, std::enable_if_t<std::is_integral_v<T>, int> = 0>
    explicit fstring_dyn(T n) { resize(n); }

    // A CHARACTER VALUE of its own length — a TRIM/ADJUSTL/REPEAT result or
    // any concatenation, which the runtime spells as std::string.  A
    // deferred-length CHARACTER takes its length from such a value (it has
    // no length of its own), and the value IS the bytes: reading them
    // through ``operator const char*`` instead would strlen them, losing an
    // interior NUL and, for the constructor path, not converting at all
    // (measured: gap_dg_elemental_function_3's ``c = adjustl(c)``, where the
    // implied-DO's element conversion had no candidate).
    fstring_dyn(const std::string& s) : data_(s) {}

    // ALLOCATE(CHARACTER(LEN=n) :: var) — set the declared length.  The
    // content is undefined after ALLOCATE; space-fill so LEN_TRIM()/TRIM()
    // behave like an empty string (Fortran's space-padding convention).
    template<typename T, std::enable_if_t<std::is_integral_v<T>, int> = 0>
    void resize(T n) { data_.assign(_clamp_char_len(n), ' '); }

    // LEN() — current declared length
    size_t len() const { return data_.size(); }
    size_t size() const { return data_.size(); }
    size_t capacity() const { return data_.size(); }

    // LEN_TRIM() — length without trailing spaces
    size_t len_trim() const {
        size_t i = data_.size();
        while (i > 0 && data_[i-1] == ' ') i--;
        return i;
    }

    // TRIM() — trimmed copy (std::string, matching f2c::trim(fstring<N>))
    std::string trim() const {
        return std::string(data_.data(), len_trim());
    }

    const char* data() const { return data_.data(); }
    char* data() { return &data_[0]; }

    // 1-based indexing (Fortran convention)
    char& operator()(size_t i) { return data_[i - 1]; }

    // Section notation s({lo, hi}) — the Fortran s(lo:hi), read+write.
    substr_proxy<fstring_dyn> operator()(std::initializer_list<int> il) {
        size_t lo, hi; substr_bounds(il, data_.size(), lo, hi);
        return substr_proxy<fstring_dyn>(*this, lo, hi);
    }
    char operator()(size_t i) const { return data_[i - 1]; }

    // 0-based indexing (generated-code compatibility)
    char& flat_elem(size_t i) { return data_[i]; }
    char flat_elem(size_t i) const { return data_[i]; }

    // Substring: s(i:j) — 1-based, inclusive
    std::string substr(size_t i, size_t j) const {
        if (i < 1) i = 1;
        if (j > data_.size()) j = data_.size();
        if (i > j) return "";
        return std::string(data_.data() + (i - 1), j - i + 1);
    }

    // s(i:) — from i to end
    std::string substr_from(size_t i) const {
        return substr(i, data_.size());
    }

    // ── Fortran assignment: copy src, pad/truncate to this length ──

    void assign(const char* s, size_t n) {
        size_t copy = n < data_.size() ? n : data_.size();
        if (copy > 0 && s) std::memmove(&data_[0], s, copy);
        if (copy < data_.size())
            std::memset(&data_[0] + copy, ' ', data_.size() - copy);
    }

    template<size_t M>
    fstring_dyn& operator=(const fstring<M>& rhs) {
        assign(rhs.data(), rhs.capacity());
        return *this;
    }

    fstring_dyn& operator=(const fstring_view& rhs) {
        assign(rhs.data(), rhs.len());
        return *this;
    }

    fstring_dyn& operator=(const char* s) {
        assign(s, s ? std::strlen(s) : 0);
        return *this;
    }

    fstring_dyn& operator=(const std::string& s) {
        assign(s.data(), s.size());
        return *this;
    }

    fstring_dyn& operator=(char c) {
        if (data_.size() > 0) {
            std::memset(&data_[0], ' ', data_.size());
            data_[0] = c;
        }
        return *this;
    }

    fstring_dyn& operator=(const fstring_dyn&) = default;

    // MOVE assignment takes the source's whole state — the value INCLUDING its
    // length, because a moved-from object has no value to conform to.  It must
    // be declared: a user-declared copy assignment suppresses the implicit
    // move assignment, so `dst = std::move(fresh)` silently selected the COPY
    // rule and conformed to the target's old width (measured: an element
    // rebuilt at the source's length was truncated back).
    //
    // The COPY CONSTRUCTOR must then be stated as well: declaring a move
    // assignment suppresses it, and every container copy (``std::vector``
    // growth, ``arr``'s initializer list) needs it.
    fstring_dyn(const fstring_dyn&) = default;
    fstring_dyn& operator=(fstring_dyn&&) = default;

    // ── Substring assignment: s(lo:hi) = src ──

    void write_substr(size_t lo, size_t hi, const char* src) {
        if (!src) return;
        write_substr(lo, hi, src, std::strlen(src));
    }

    void write_substr(size_t lo, size_t hi, char c) {
        write_substr(lo, hi, &c, 1);
    }

    void write_substr(size_t lo, size_t hi, const char* src, size_t src_len) {
        if (!src) return;
        if (lo < 1) lo = 1;
        if (hi > data_.size()) hi = data_.size();
        if (lo > hi) return;
        size_t range = hi - lo + 1;
        size_t copy = src_len < range ? src_len : range;
        std::memmove(&data_[lo - 1], src, copy);
        if (copy < range)
            std::memset(&data_[lo - 1] + copy, ' ', range - copy);
    }

    template<size_t M>
    void write_substr(size_t lo, size_t hi, const fstring<M>& other) {
        write_substr(lo, hi, other.data(), other.capacity());
    }

    void write_substr(size_t lo, size_t hi, const std::string& s) {
        write_substr(lo, hi, s.data(), s.size());
    }

    void write_substr(size_t lo, size_t hi, const fstring_view& other) {
        write_substr(lo, hi, other.data(), other.len());
    }

    // ── Fortran lexical comparison (space-padded) ──
    // Full operator family, mirroring fstring_view: without the const char*
    // / char / fstring_view / fstring<M> overloads, `s != "Y"` would bind
    // to the built-in pointer comparison through operator const char*()
    // (always true), silently breaking CHARACTER(LEN=LEN(dummy)) vs
    // literal/dummy comparisons (gap_fstring_dyn_literal_cmp).

    bool operator==(const fstring_dyn& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data_.data(), rhs.data_.size()) == 0;
    }
    bool operator!=(const fstring_dyn& rhs) const { return !(*this == rhs); }
    bool operator<(const fstring_dyn& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data_.data(), rhs.data_.size()) < 0;
    }
    bool operator<=(const fstring_dyn& rhs) const { return !(rhs < *this); }
    bool operator>(const fstring_dyn& rhs) const { return rhs < *this; }
    bool operator>=(const fstring_dyn& rhs) const { return !(*this < rhs); }

    // Compare with const char* (e.g. `IF (S == 'Y')` → s == "Y")
    bool operator==(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_.data(), data_.size(), s, std::strlen(s)) == 0;
    }
    bool operator!=(const char* s) const { return !(*this == s); }
    bool operator<(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_.data(), data_.size(), s, std::strlen(s)) < 0;
    }
    bool operator<=(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_.data(), data_.size(), s, std::strlen(s)) <= 0;
    }
    bool operator>(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_.data(), data_.size(), s, std::strlen(s)) > 0;
    }
    bool operator>=(const char* s) const {
        if (!s) s = "";
        return fortran_str_compare(data_.data(), data_.size(), s, std::strlen(s)) >= 0;
    }

    // Compare with single char (1-char string padded to the dyn length)
    bool operator==(char c) const {
        return fortran_str_compare(data_.data(), data_.size(), &c, 1) == 0;
    }
    bool operator!=(char c) const { return !(*this == c); }
    bool operator<(char c) const {
        return fortran_str_compare(data_.data(), data_.size(), &c, 1) < 0;
    }
    bool operator<=(char c) const {
        return fortran_str_compare(data_.data(), data_.size(), &c, 1) <= 0;
    }
    bool operator>(char c) const {
        return fortran_str_compare(data_.data(), data_.size(), &c, 1) > 0;
    }
    bool operator>=(char c) const {
        return fortran_str_compare(data_.data(), data_.size(), &c, 1) >= 0;
    }

    // Compare with assumed-length CHARACTER(LEN=*) (fstring_view)
    bool operator==(const fstring_view& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data(), rhs.len()) == 0;
    }
    bool operator!=(const fstring_view& rhs) const { return !(*this == rhs); }
    bool operator<(const fstring_view& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data(), rhs.len()) < 0;
    }
    bool operator<=(const fstring_view& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data(), rhs.len()) <= 0;
    }
    bool operator>(const fstring_view& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data(), rhs.len()) > 0;
    }
    bool operator>=(const fstring_view& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   rhs.data(), rhs.len()) >= 0;
    }

    // Compare with fixed-length CHARACTER*n (fstring<M>) — uses M directly,
    // never the implicit const char* conversion (strlen over non-null-
    // terminated storage is undefined behavior).
    template<size_t M>
    bool operator==(const fstring<M>& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(), rhs.data(), M) == 0;
    }
    template<size_t M>
    bool operator!=(const fstring<M>& rhs) const { return !(*this == rhs); }
    template<size_t M>
    bool operator<(const fstring<M>& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(), rhs.data(), M) < 0;
    }
    template<size_t M>
    bool operator<=(const fstring<M>& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(), rhs.data(), M) <= 0;
    }
    template<size_t M>
    bool operator>(const fstring<M>& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(), rhs.data(), M) > 0;
    }
    template<size_t M>
    bool operator>=(const fstring<M>& rhs) const {
        return fortran_str_compare(data_.data(), data_.size(), rhs.data(), M) >= 0;
    }

    // Compare with std::string (TRIM/ADJUSTL/REPEAT/concat results).
    // Friends serve both `fstring_dyn op std::string` and
    // `std::string op fstring_dyn` without converting std::string into a
    // temporary fstring_dyn, using Fortran space-padded comparison
    // (F2023 10.1.5.5.1).
    friend bool operator==(const fstring_dyn& a, const std::string& b) {
        return fortran_str_compare(a.data_.data(), a.data_.size(),
                                   b.data(), b.size()) == 0;
    }
    friend bool operator==(const std::string& a, const fstring_dyn& b) {
        return b == a;
    }
    friend bool operator!=(const fstring_dyn& a, const std::string& b) {
        return !(a == b);
    }
    friend bool operator!=(const std::string& a, const fstring_dyn& b) {
        return !(b == a);
    }
    friend bool operator<(const fstring_dyn& a, const std::string& b) {
        return fortran_str_compare(a.data_.data(), a.data_.size(),
                                   b.data(), b.size()) < 0;
    }
    friend bool operator<(const std::string& a, const fstring_dyn& b) {
        return b > a;
    }
    friend bool operator<=(const fstring_dyn& a, const std::string& b) {
        return fortran_str_compare(a.data_.data(), a.data_.size(),
                                   b.data(), b.size()) <= 0;
    }
    friend bool operator<=(const std::string& a, const fstring_dyn& b) {
        return b >= a;
    }
    friend bool operator>(const fstring_dyn& a, const std::string& b) {
        return fortran_str_compare(a.data_.data(), a.data_.size(),
                                   b.data(), b.size()) > 0;
    }
    friend bool operator>(const std::string& a, const fstring_dyn& b) {
        return b < a;
    }
    friend bool operator>=(const fstring_dyn& a, const std::string& b) {
        return fortran_str_compare(a.data_.data(), a.data_.size(),
                                   b.data(), b.size()) >= 0;
    }
    friend bool operator>=(const std::string& a, const fstring_dyn& b) {
        return b <= a;
    }

    // Compare with a SUBSTRING value (``s(lo:hi)`` — a substr_proxy over any
    // string class).  Fortran compares the two as space-padded CHARACTER
    // values, and the proxy exposes exactly that (its data()/size()); without
    // this the only candidates were its implicit std::string conversion and
    // a scalar-vs-element comparison family that asks this class the
    // question directly (``arr<fstring_dyn,1> == a(i:i)``).
    template<typename Q>
    bool operator==(const substr_proxy<Q>& q) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   q.data(), q.size()) == 0;
    }
    template<typename Q>
    bool operator!=(const substr_proxy<Q>& q) const { return !(*this == q); }
    template<typename Q>
    bool operator<(const substr_proxy<Q>& q) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   q.data(), q.size()) < 0;
    }
    template<typename Q>
    bool operator<=(const substr_proxy<Q>& q) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   q.data(), q.size()) <= 0;
    }
    template<typename Q>
    bool operator>(const substr_proxy<Q>& q) const {
        return fortran_str_compare(data_.data(), data_.size(),
                                   q.data(), q.size()) > 0;
    }
    template<typename Q>
    bool operator>=(const substr_proxy<Q>& q) const { return !(*this < q); }
    // Reverse order keeps `substr_proxy op fstring_dyn` exact instead of
    // becoming ambiguous between substr_proxy's `operator std::string()`
    // (with the std::string friends above) and fstring_dyn's
    // `operator const char*()` (with substr_proxy's const char* overloads).
    template<typename Q>
    friend bool operator==(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d == q;
    }
    template<typename Q>
    friend bool operator!=(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d != q;
    }
    template<typename Q>
    friend bool operator<(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d > q;
    }
    template<typename Q>
    friend bool operator<=(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d >= q;
    }
    template<typename Q>
    friend bool operator>(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d < q;
    }
    template<typename Q>
    friend bool operator>=(const substr_proxy<Q>& q, const fstring_dyn& d) {
        return d <= q;
    }

    // Implicit conversion to const char* (for passing to C functions)
    operator const char*() const { return data_.data(); }

private:
    std::string data_;
};

// ``char_array_elem_len`` — the ELEMENT length of a CHARACTER array, read
// from the array itself.  One question, one name, and each shape of CHARACTER
// array answers it with whatever carries the fact:
//
//   f2c::fstrs_view            the hidden ABI length (assumed / dummy length)
//   f2c::fortran_array<..>     the descriptor's own element size (deferred)
//   f2c::arr<fstring<N>>       the element's N (fixed length — known at
//                              compile time, but askable at runtime too)
//   fstring<N> [M] / farrs     the same, for the inline/bare array views
//
// This is what fills the ABI's hidden string-length slot when the length is
// not a compile-time fact (see ``abi.call_lowering.char_array_hidden_len``).
// Whether an array object STATES its own element width.  An object that
// packs its elements at a run-time width has to record it (there is no
// ``fstring<N>`` N to read), and this is the one member every such object
// names.  Asked structurally so a second such representation needs no edit
// here.
template<typename A, typename = void>
struct has_elem_len : std::false_type {};
template<typename A>
struct has_elem_len<A, std::void_t<
    decltype(std::declval<const A&>().elem_len())>> : std::true_type {};

inline size_t char_array_elem_len(const fstrs_view& s) { return s.len(); }
inline size_t char_array_elem_len(const fstrs_view::section& s) { return s.elem_len(); }

template <size_t N>
inline size_t char_array_elem_len(const fstring<N>&) { return N; }

inline size_t char_array_elem_len(const fstring_view& s) { return s.len(); }
inline size_t char_array_elem_len(const fstring_dyn& s) { return s.len(); }
inline size_t char_array_elem_len(const std::string& s) { return s.size(); }

// A CHARACTER array whose elements have a DEFERRED length crosses as its own
// descriptor; the element length is the size the ALLOCATE recorded in it.
template <size_t N, int Rank>
inline size_t char_array_elem_len(const fortran_array<fstring<N>, Rank>& d) {
    if constexpr (N > 0) {
        const ptrdiff_t sp = d.elem_len_bytes();
        return sp > 0 ? static_cast<size_t>(sp) : N;
    }
    return static_cast<size_t>(d.elem_len_bytes());
}

// An OWNING dynamic-string element carries its own width (a std::string
// apiece), so the descriptor's span is only the element's SIZE IN BYTES —
// 32 for ``std::string`` — not the Fortran length the hidden ABI slot must
// carry.  The elements are the authority (measured:
// gap_dg_deferred_character_37 passed 32 as the element length of a
// ``character(len=2)`` array).
template <int Rank>
inline size_t char_array_elem_len(const fortran_array<fstring_dyn, Rank>& d) {
    return d.size() > 0 ? d.base()[0].len() : 0;
}

// The element length of an element TYPE, without an element to read it from
// — the answer for a ZERO-SIZE array, whose storage has no element 0 to
// consult.  A fixed-length element states it in its type (``fstring<N>``);
// a deferred one cannot (its length is a runtime fact the empty array's
// storage does not carry), and 0 is the honest answer there.
template <size_t N>
inline size_t char_array_elem_len_of_type(const fstring<N>*) { return N; }
inline size_t char_array_elem_len_of_type(const fstring_dyn*) { return 0; }
inline size_t char_array_elem_len_of_type(const std::string*) { return 0; }

template<typename T, int Rank>
inline size_t char_array_elem_len(const arrs_section<T, Rank>& a) {
    return a.size() > 0 ? char_array_elem_len(a.flat_elem(0))
                        : char_array_elem_len_of_type(static_cast<const T*>(nullptr));
}

template <typename SV,
          std::enable_if_t<std::decay_t<SV>::_f2c_is_descriptor_slice, int> = 0>
inline size_t char_array_elem_len(const SV& s) {
    return s.char_elem_len();
}

// A CHARACTER array view of any kind — ``f2c::arr<fstring<N>>`` (owning or
// non-owning), ``farrs`` inline storage, a slice proxy.  Its element answer
// comes from element 0's own type, never from ``sizeof``: a CHARACTER
// element's C++ type is not its declared width.  ``decltype`` on the
// element access is unevaluated, so the empty case reads no storage.
template <typename T, typename = decltype(
    std::declval<const T&>().data(),
    std::declval<const T&>().extent(0))>
inline size_t char_array_elem_len(const T& a) {
    using Elem = std::remove_cv_t<std::remove_reference_t<
        decltype(std::declval<const T&>().data()[0])>>;
    if (a.extent(0) <= 0) return char_array_elem_len_of_type(
        static_cast<const Elem*>(nullptr));
    return char_array_elem_len(a.data()[0]);
}

// A character-array ABI actual is a flat byte sequence, not an array of
// owning fstring_dyn objects.  This call-scoped pack keeps that layout and
// makes copy-back explicit so INTENT(IN) and parenthesized actuals stay read-only.
class char_array_pack {
public:
    template<typename Src>
    char_array_pack(const Src& src, std::initializer_list<ptrdiff_t> extents, size_t elem_len)
        : _extents(extents), _count(1), _elem(elem_len) {
        for (ptrdiff_t extent : _extents) _count *= static_cast<size_t>(extent > 0 ? extent : 0);
        _bytes.resize(_count * _elem);
        for (size_t i = 0; i < _count; ++i) {
            auto&& element = src.flat_elem(static_cast<int>(i));
            if (_elem) std::memcpy(_bytes.data() + i * _elem, element.data(), _elem);
        }
    }
    char* data() { return _bytes.data(); }
    const char* data() const { return _bytes.data(); }
    int size() const { return static_cast<int>(_count); }
    fstring_view flat_elem(int i) const {
        return fstring_view(const_cast<char*>(_bytes.data() + static_cast<size_t>(i) * _elem), _elem);
    }
    size_t elem_len() const { return _elem; }
    int extent(int dim) const {
        return dim >= 0 && static_cast<size_t>(dim) < _extents.size() ? static_cast<int>(_extents[dim]) : 0;
    }
    template<typename Dst>
    void copy_to(Dst& dst) const {
        if (!_elem) return;
        for (size_t i = 0; i < _count; ++i) {
            auto&& element = dst.flat_elem(static_cast<int>(i));
            element = fstring_view(const_cast<char*>(_bytes.data() + i * _elem), _elem);
        }
    }
private:
    std::vector<char> _bytes;
    std::vector<ptrdiff_t> _extents;
    size_t _count;
    size_t _elem;
};

inline size_t char_array_elem_len(const char_array_pack& a) { return a.elem_len(); }

// A CHARACTER SECTION VALUE — ``cc(1:0)``, a ``slice_view<R>`` over a
// deferred-length array.  It is not one of the storage-shaped views above
// (no ``data()``/``extent(0)``), so the arm above cannot see it; it does
// state the runtime's ONE materialization hook, ``to_arr()``, which every
// array operand carries.  Materializing is free for a contiguous section —
// the hook returns a non-owning view of the same storage — and the answer
// is then the element answer for the materialized shape, so no second
// spelling of "how wide is one element" is introduced.
//
// The gate excludes anything the arm above already answers, or the two
// would be ambiguous for every type that states BOTH spellings.
template <typename T, typename = void>
struct _char_has_storage_face : std::false_type {};
template <typename T>
struct _char_has_storage_face<T, std::void_t<
    decltype(std::declval<const T&>().data()),
    decltype(std::declval<const T&>().extent(0))>> : std::true_type {};

template <typename T, typename = void>
struct _char_is_descriptor_slice : std::false_type {};
template <typename T>
struct _char_is_descriptor_slice<
    T, std::enable_if_t<std::decay_t<T>::_f2c_is_descriptor_slice>> : std::true_type {};

template <typename T, typename = decltype(
    std::declval<const T&>().to_arr()),
    std::enable_if_t<!_char_has_storage_face<T>::value
                     && !_char_is_descriptor_slice<T>::value, int> = 0>
inline size_t char_array_elem_len(const T& a) {
    auto av = a.to_arr();
    return char_array_elem_len(av);
}

// EOSHIFT's default BOUNDARY for a runtime-length CHARACTER element — the
// blank of the ARRAY's element width (F2018 16.9.71: the result "has the
// same type and type parameters as ARRAY", and the default BOUNDARY is a
// blank CHARACTER).  ``fstring_dyn`` carries no width of its own, so the
// array is what says how wide the blank must be — the same
// ``char_array_elem_len`` every other width question here goes through.
//
// The primary template (the element type's own zero/blank) is in
// array_intrinsics_v2.h, which cannot name ``fstring_dyn``; this overload is
// reached through ADL from the EOSHIFT bodies there.  Measured:
// gap_dg_deferred_character_37's ``eoshift(res1, -1)`` over a
// ``character(len=:), allocatable`` array left a ZERO-WIDTH vacated element,
// and the packed result then recorded element length 0 for the whole array.
template <int N>
inline fstring_dyn eoshift_default_boundary_of(const arr<fstring_dyn, N>& a) {
    return fstring_dyn(std::string(char_array_elem_len(a), ' '));
}

// ── SIZEOF / STORAGE_SIZE of a CHARACTER-array DESCRIPTOR ─────────────
// ``array_intrinsics_v2.h`` owns both questions for the array-like shapes,
// and its descriptor overloads read the element's BYTE SPAN — correct for
// every element whose storage is a C++ object, and WRONG for a CHARACTER
// one: the span of a deferred-length element is the width of the C++ string
// object (32 for ``fstring_dyn``), not the LEN the ALLOCATE recorded. A
// ``character(len=10), allocatable :: a(:)`` with 5 elements therefore
// answered 160 bytes instead of 50, and the test that pins it
// (gap_dg_pr98408's ``sizeof(a) .ne. 50``) failed.
//
// ``char_array_elem_len`` is the ONE authority for "how many characters is
// one element", stated above for every character spelling, so these two
// overloads only multiply by the element count. They are declared HERE
// rather than beside the others because ``fstring``/``fstring_dyn`` and the
// descriptor template must all be complete — and they are more specialized
// than the generic descriptor overloads, so a fixed-length element
// (``fstring<10>``) resolves to them as well, which is the same answer the
// generic one would have given (10 bytes per element either way).
template <size_t N, int Rank>
inline size_t size_of(const fortran_array<fstring<N>, Rank>& a) {
    return static_cast<size_t>(a.size()) * N;
}

template <int Rank>
inline size_t size_of(const fortran_array<fstring_dyn, Rank>& a) {
    return static_cast<size_t>(a.size()) * char_array_elem_len(a);
}

// The PACKED form: the element width is the descriptor's own recorded
// element size, which ``char_array_elem_len`` already answers for every
// CHARACTER array shape (``fortran_array<fstring<N>>`` → ``elem_len_bytes``).
template <int Rank>
inline size_t size_of(const fortran_array<fstring<0>, Rank>& a) {
    return static_cast<size_t>(a.size()) * char_array_elem_len(a);
}

template <size_t N, int Rank>
inline f2c_i8 storage_size(const fortran_array<fstring<N>, Rank>& a) {
    (void)a;
    return static_cast<f2c_i8>(N) * 8;
}

template <int Rank>
inline f2c_i8 storage_size(const fortran_array<fstring_dyn, Rank>& a) {
    return static_cast<f2c_i8>(char_array_elem_len(a)) * 8;
}

template <int Rank>
inline f2c_i8 storage_size(const fortran_array<fstring<0>, Rank>& a) {
    return static_cast<f2c_i8>(char_array_elem_len(a)) * 8;
}

// ── The hidden result buffer of a CHARACTER-valued function call ──────
// A Fortran function returning CHARACTER passes its result through a hidden
// FIRST argument (``f_(char* retbuf, len_t retlen, ...)``), exactly as an
// array-valued one passes ``f2c::result_slot`` — and for the same reason the
// buffer belongs to the CALLER: the callee writes into storage it did not
// allocate.
//
// When the result length is a compile-time fact the buffer is an
// ``fstring<N>`` at the call site and no helper is needed.  When it is not —
// the result declaration inherits its length from an assumed-length dummy
// (``CHARACTER(LEN(s)) result``), so the width is fixed once per CALL by an
// expression over the caller's own actuals — the buffer has to be told its
// width at run time.  ``f2c::retbuf`` builds that object: an ``fstring_dyn``
// resized to the width the caller computed, which is the SAME runtime-length
// string type the declaration lowerer already gives a
// ``CHARACTER(LEN=<run-time expr>)`` object.  One runtime-length string type
// in the tree, and the hidden slot carries the caller's own expression, so
// the buffer and the length argument cannot disagree.
//
// (``fstring_dyn`` is a std::string under resize+reserve semantics, so the
// callee's space-padding/truncation writes stay inside the buffer.)
inline fstring_dyn retbuf(size_t len) {
    return fstring_dyn(len);
}

// fstring_view::operator=(const fstring_dyn&) — a local automatic-length
// CHARACTER (``CHARACTER(LEN=LEN(dummy))``, lowered to fstring_dyn) writing
// into an assumed-length CHARACTER array element view.  Same Fortran
// assignment semantics as the other fstring_view overloads: copy, pad with
// spaces / truncate to the element length.
inline fstring_view& fstring_view::operator=(const fstring_dyn& rhs) {
    assign(rhs.data(), rhs.len());
    return *this;
}

// fstrs_view::to_arr() — the CHARACTER array's materialization, the mirror of
// ``fortran_array::to_arr()`` / ``slice_view::to_arr()``.  Each element copies
// through ``fstring_dyn``'s own assignment, so space-padding and truncation
// are the semantics CHARACTER assignment already states — no second
// implementation of them here.  Define-side length is the element length the
// view carries (the hidden ABI string-length argument), which is exactly what
// the declaring side recorded.
inline arr<fstring_dyn, 1> fstrs_view::to_arr() const {
    const int n = static_cast<int>(count());
    const size_t elem = size();
    arr<fstring_dyn, 1> r(std::array<int, 1>{n});
    r.resize_each(elem);
    fstring_dyn* dst = r.data();
    for (int i = 0; i < n; ++i)
        dst[i] = flat_elem(i);
    return r;
}

inline arr<fstring_dyn, 1> fstrs_view::section::to_arr() const {
    const int n = size();
    const size_t elem = elem_len();
    arr<fstring_dyn, 1> r(std::array<int, 1>{n});
    r.resize_each(elem);
    fstring_dyn* dst = r.data();
    for (int i = 0; i < n; ++i)
        dst[i] = flat_elem(i);
    return r;
}

template<>
struct array_traits<fstrs_view> {
    static constexpr bool is_array = true;
    using value_type = fstring_dyn;
    static constexpr int static_parent_rank = dynamic_rank;
    static constexpr int static_result_rank = dynamic_rank;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = false;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const fstrs_view& a) { return a.rank(); }
    static std::size_t size(const fstrs_view& a) { return a.count(); }
    static std::ptrdiff_t extent(const fstrs_view& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const fstrs_view& a, int d) { return a.lbound(d); }
    static bool runtime_contiguous(const fstrs_view&) { return false; }
    static fstring_dyn flat_elem(const fstrs_view& a, std::size_t i) {
        fstring_dyn d(a.size());
        d = a.flat_elem(static_cast<int>(i));
        return d;
    }
    static fstring_view flat_elem_mut(fstrs_view& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<fstring_dyn, 1> copy_owned_flat(const fstrs_view& a) { return a.to_arr(); }
};

template<>
struct array_traits<fstrs_view::section> {
    static constexpr bool is_array = true;
    using value_type = fstring_dyn;
    static constexpr int static_parent_rank = 1;
    static constexpr int static_result_rank = 1;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const fstrs_view::section&) { return 1; }
    static std::size_t size(const fstrs_view::section& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const fstrs_view::section& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const fstrs_view::section&, int) { return 1; }
    static bool runtime_contiguous(const fstrs_view::section&) { return false; }
    static fstring_dyn flat_elem(const fstrs_view::section& a, std::size_t i) {
        fstring_dyn d(a.elem_len());
        d = a.flat_elem(static_cast<int>(i));
        return d;
    }
    static fstring_view flat_elem_mut(fstrs_view::section& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<fstring_dyn, 1> copy_owned_flat(const fstrs_view::section& a) { return a.to_arr(); }
};

// fstrs_view copy assignment — see the declaration's comment.
inline fstrs_view& fstrs_view::operator=(const fstrs_view& x) {
    if (this == &x) return *this;
    auto v = x.to_arr();
    const int n = static_cast<int>(count());
    const int m = static_cast<int>(v.capacity());
    const int k = n < m ? n : m;
    for (int i = 0; i < k; ++i) {
        fstring_view e = flat_elem(i);
        e = v.data()[i];
    }
    return *this;
}

// ── The pointer-array face of a PACKED CHARACTER association ────────────
//
// ``ptr_array<fstring<0>>`` denotes an array of CHARACTERs whose element
// length is a RUNTIME value (see ``_ptr_runtime_char``).  Its elements are
// packed characters ``elem_len()`` bytes apart, so the members that must name
// one are stated here, where the string family is complete — the same
// arrangement ``fstrs_view::to_arr`` and ``char_array_elem_len`` use for the
// descriptor spelling of the same array.
template<int Rank>
struct _ptr_to_arr_type<fstring<0>, Rank> {
    using type = arr<fstring_dyn, (Rank > 0 ? Rank : 1)>;
};
template<>
struct _ptr_flat_arr_type<fstring<0>> { using type = arr<fstring_dyn, 1>; };

template<typename T, int Rank>
template<typename U, std::enable_if_t<_ptr_runtime_char_v<U>, int>>
inline fstring_view ptr_array<T, Rank>::elem_view(const T* at) const {
    return fstring_view(const_cast<char*>(reinterpret_cast<const char*>(at)),
                        _elem_span());
}

// The association as an OWNING rank-1 array of CHARACTER/element values.
template<typename T, int Rank>
inline typename _ptr_flat_arr_type<T>::type ptr_array<T, Rank>::to_arr_flat() const {
    if constexpr (_ptr_runtime_char_v<T>) {
        const int n = static_cast<int>(size_);
        const std::size_t w = _elem_span();
        arr<fstring_dyn, 1> r(n);
        if (data_ != nullptr) {
            for (int i = 0; i < n; ++i) {
                const char* at =
                    reinterpret_cast<const char*>(data_)
                    + _flat_byte_off(static_cast<std::size_t>(i));
                r.data()[i].resize(w);
                r.data()[i].assign(at, w);
            }
        }
        return r;
    } else {
        arr<T, 1> r(static_cast<int>(size_));
        if (data_ != nullptr)
            for (std::size_t i = 0; i < size_; ++i)
                _assign_elem(r.data()[i], flat_elem(i));
        return r;
    }
}

// Rank-preserving materialization at compile-time rank SR.
template<typename T, int Rank>
template<int SR>
inline typename _ptr_to_arr_type<T, SR>::type ptr_array<T, Rank>::to_arr_ranked() const {
    static_assert(SR > 0, "to_arr_ranked requires positive rank");
    std::array<int, SR> dims{};
    if (ndim_ >= SR) {
        for (int k = 0; k < SR; ++k) {
            const int e = extent(k);
            dims[k] = e > 0 ? e : 0;
        }
    } else if constexpr (SR == 1) {
        dims[0] = static_cast<int>(size_);
    } else {
        const int n = static_cast<int>(size_);
        dims[0] = n > 0 ? n : 0;
        for (int k = 1; k < SR; ++k) dims[k] = n > 0 ? 1 : 0;
    }
    if constexpr (_ptr_runtime_char_v<T>) {
        const std::size_t w = _elem_span();
        arr<fstring_dyn, SR> r(dims);
        const int total = r.capacity();
        const int n = static_cast<int>(size_) < total ? static_cast<int>(size_) : total;
        if (data_ != nullptr) {
            for (int i = 0; i < n; ++i) {
                const char* at =
                    reinterpret_cast<const char*>(data_)
                    + _flat_byte_off(static_cast<std::size_t>(i));
                r.data()[i].resize(w);
                r.data()[i].assign(at, w);
            }
        }
        return r;
    } else {
        arr<T, SR> r(dims);
        const int total = r.capacity();
        const std::size_t n = static_cast<std::size_t>(total) < size_
                                  ? static_cast<std::size_t>(total) : size_;
        if (data_ != nullptr)
            for (std::size_t i = 0; i < n; ++i)
                _assign_elem(r.data()[i], flat_elem(i));
        return r;
    }
}

// The association as an OWNING array of values at its declared rank (rank 1
// when Rank == 0) — the materialization every shared array operator asks for.
template<typename T, int Rank>
inline typename _ptr_to_arr_type<T, Rank>::type ptr_array<T, Rank>::to_arr() const {
    return to_arr_ranked<(Rank > 0 ? Rank : 1)>();
}

// ``p => x`` where x is the assumed-length / assumed-shape CHARACTER array a
// dummy is bound as (``fstrs_view``).  The pointer's LEN is the TARGET's
// (F2018 7.4.4.2 — for a DEFERRED length parameter; a declared one was fixed
// at procedure entry and ``len_bound_`` says so), and the target's shape is
// the association's shape.
template<typename T, int Rank>
template<typename U, std::enable_if_t<_ptr_runtime_char_v<U>, int>>
inline void ptr_array<T, Rank>::bind_to(const fstrs_view& target) {
    data_ = reinterpret_cast<T*>(const_cast<char*>(target.data()));
    size_ = target.count();
    assoc_ = target.data() != nullptr;
    owns_ = false;
    stride_ = 1;
    lb_ = 1;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    const int _r = target.rank();
    for (int k = 0; k < _r && k < 7; ++k) {
        _e[k] = static_cast<int>(target.extent(k));
        lbs_[k] = static_cast<int>(target.lbound(k));
    }
    if (_r > 0) lb_ = lbs_[0];
    set_shape(_r, _e);
    if (!len_bound_) elem_ = target.size();
}

// ``p => a(:)(2:3)`` — the association takes the SECTION's windows: the
// first one's address and width, and the byte distance between consecutive
// ones, which the view answers through the same per-element interface the
// I/O runtime walks.  See the declaration in f2c_ptr_array.h.
template<typename T, int Rank>
template<typename S>
inline void ptr_array<T, Rank>::bind_to(const elem_substr_view<S>& target) {
    static_assert(_ptr_is_packed_char_v<T>,
                  "a substring association is a strided CHARACTER window; "
                  "only a CHARACTER element type can designate one");
    const int n = target.size();
    size_ = static_cast<std::size_t>(n > 0 ? n : 0);
    assoc_ = n > 0;
    owns_ = false;
    lb_ = 1;
    ndim_ = 1;
    ext_[0] = static_cast<int>(size_);
    if (n <= 0) {
        data_ = nullptr;
        stride_ = 1;
        return;
    }
    const auto w0 = target.flat_elem(0);
    data_ = reinterpret_cast<T*>(const_cast<char*>(w0.data()));
    if constexpr (_ptr_runtime_char_v<T>) {
        if (!len_bound_) elem_ = w0.capacity();
    }
    // The stride is expressed in THIS container's elements, so it is the
    // byte distance divided by the width one element covers — 1 whenever the
    // windows are their elements (a plain section).
    const std::size_t w = _elem_span() ? _elem_span() : 1;
    if (n > 1) {
        const auto w1 = target.flat_elem(1);
        stride_ = static_cast<int>(
            (static_cast<const char*>(w1.data())
             - static_cast<const char*>(w0.data())) / static_cast<ptrdiff_t>(w));
    } else {
        stride_ = 1;
    }
}

// The same element copied into a MATERIALIZED dynamic string, whose fresh
// value is zero wide — defined here because ``fstring_dyn`` is completed
// only after ``_marker_elem``'s own definition above.
template <typename T, int Rank>
inline void fortran_array<T, Rank>::_copy_marker_elem(
        fstring_dyn* dst, ptrdiff_t flat_off) const {
    fstring_view e = _marker_elem(flat_off);
    dst->resize(e.capacity());
    *dst = e;
}

// ── Flat character buffer of an array of OWNING dynamic strings ──
// ``char_array_elems`` hands out the flat character storage of an array whose
// elements are CHARACTER — true whenever an element IS its characters
// (``fstring<N>``, the bare ``fstring<0>`` marker).  An element that OWNS a
// dynamic string (``fstring_dyn``) is a ``std::string`` apiece, so the
// array's bytes are the strings' pointers, not the characters: reinterpreting
// them as a flat buffer reads heap addresses as text (measured: the emitted
// characters came out as pointer bytes).
//
// Fortran associates such an actual with a CHARACTER-array dummy through a
// copy-in TEMPORARY (F2018 15.5.5.2), and that temporary is exactly the flat
// buffer returned here — the caller declares it, it lives for the call, and
// the descriptor is built over its characters.  The copy goes through
// ``fstring_dyn``'s own ``data()``/``len()``, so no second statement of a
// string's bytes is made here.
// The COPY-OUT half: a callee that wrote through the flat copy-in temporary
// hands its characters back to the owning elements.  Each element takes the
// width the copy was made at, the same ``elem`` the descriptor carried.
// The NATIVE-DESCRIPTOR form of both halves: it exposes ``base()`` and no
// ``data()`` method (its ``data`` is the layout FIELD), so the generic
// overloads below cannot deduce its element — the materialized
// ``to_arr()`` view is the array's own answer, and the rule is then the
// same one.
template <int Rank>
inline fstring_dyn char_array_flat(const fortran_array<fstring_dyn, Rank>& src);

template <int Rank>
inline void char_array_unflat(fortran_array<fstring_dyn, Rank>& dst,
                              const fstring_dyn& buf, size_t elem);

template <typename Dst,
          typename Elem = std::decay_t<decltype(
              std::declval<const Dst&>().data()[0])>,
          std::enable_if_t<std::is_same_v<Elem, fstring_dyn>, int> = 0>
inline void char_array_unflat(Dst& dst, const fstring_dyn& buf, size_t elem) {
    const int n = static_cast<int>(dst.capacity());
    for (int i = 0; i < n; ++i) {
        fstring_dyn& d = dst.data()[i];
        d.resize(elem);
        d = std::string(buf.data() + static_cast<size_t>(i) * elem, elem);
    }
}

template <typename Src,
          typename Elem = std::decay_t<decltype(
              std::declval<const Src&>().data()[0])>,
          std::enable_if_t<std::is_same_v<Elem, fstring_dyn>, int> = 0>
inline fstring_dyn char_array_flat(const Src& src) {
    const int n = src.capacity();
    const size_t elem = char_array_elem_len(src);
    fstring_dyn buf(static_cast<size_t>(n) * elem);
    for (int i = 0; i < n; ++i)
        std::memcpy(buf.data() + static_cast<size_t>(i) * elem,
                    src.data()[i].data(), elem);
    return buf;
}

template <int Rank>
inline fstring_dyn char_array_flat(const fortran_array<fstring_dyn, Rank>& src) {
    auto av = src.to_arr();
    return char_array_flat(av);
}

// The SECTION form of the same copy-in temporary: ``call foo(cc(1:0))`` — a
// ``slice_view`` over a deferred-length array — states the materialization
// hook rather than the storage face, so the generic arm above cannot deduce
// its element.  Materializing first is what the descriptor form above does
// for exactly the same reason, and for a contiguous section it is free.
template <typename Src,
          typename = decltype(std::declval<const Src&>().to_arr()),
          std::enable_if_t<!_char_has_storage_face<Src>::value, int> = 0>
inline fstring_dyn char_array_flat(const Src& src) {
    auto av = src.to_arr();
    return char_array_flat(av);
}

template <int Rank>
inline void char_array_unflat(fortran_array<fstring_dyn, Rank>& dst,
                              const fstring_dyn& buf, size_t elem) {
    const int n = static_cast<int>(dst.size());
    for (int i = 0; i < n; ++i) {
        fstring_dyn& d = dst.base()[i];
        d.resize(elem);
        d = std::string(buf.data() + static_cast<size_t>(i) * elem, elem);
    }
}

// ── Native-Fortran deferred-length ALLOCATABLE CHARACTER binding ──
// The scalar-character analogue of ``f2c::fortran_array``
// (fortran_descriptor.h): a ``CHARACTER(LEN=:), ALLOCATABLE`` MODULE
// variable's linker symbol is a compiler-specific descriptor object — NOT
// a std::string.  This POD mirrors that layout byte-for-byte so a generated
//   ``extern f2c::fortran_char F2C_ABI_MODULE(mod, s);``
// aliases the very object the native Fortran module defines, and a converted
// module's own definition uses the same type — the two sides can never
// disagree on the symbol's layout (gap_module_char_mixed_dealloc).  It is a
// POD exactly like fortran_array: no virtuals, no owning members, layout
// dictated by the native compiler.
//
// Layouts (gfortran verified against emitted objects + runtime probes,
// gfortran 13.3, module variable ``CHARACTER(LEN=:), ALLOCATABLE``):
//   gfortran -O1+ : {size_t len; void* data;}  16B — the emitted symbol
//              pair __m_MOD_p (data) / _F.m_MOD_p (len) carries LEN first
//              in optimized builds (verified: -O0 puts data first, -O1+
//              puts len first — alforce targets the optimized-build layout,
//              matching production and test builds).  ALLOCATE sets both
//              fields; DEALLOCATE nulls ``data`` (and, depending on the
//              gfortran code path, may also clear ``len`` — verified both
//              ways; allocated() reads ``data`` only, so the difference is
//              invisible to correct programs).
//   ifx      : same two-field {len; data} layout inferred for ifort's scalar
//              ALLOCATABLE character representation (not yet verified
//              against an ifx object).
//
// The Fortran semantics match fstring_dyn exactly (fixed length once
// ALLOCATE, space-padded/truncated assignment, TRIM/LEN_TRIM), so lowering
// emits the same method calls (``.resize`` / ``.deallocate`` / assignment /
// ``f2c::len`` / ...) for both; the type differs only in storage layout.
class char_component_ref;

class fortran_char {
public:
#ifdef F2C_ABI_IFORT
    void* data_;   // character storage; null = unallocated  (offset 0)
    size_t len_;   // declared character length  (offset 8)
#else
    size_t len_;   // declared character length  (offset 0)
    void* data_;   // character storage; null = unallocated  (offset 8)
#endif

    fortran_char()
#ifdef F2C_ABI_IFORT
        : data_(nullptr), len_(0) {}
#else
        : len_(0), data_(nullptr) {}
#endif

    fortran_char(const fortran_char& rhs)
#ifdef F2C_ABI_IFORT
        : data_(nullptr), len_(0)
#else
        : len_(0), data_(nullptr)
#endif
    {
        if (rhs.data_ != nullptr) {
            void* mem = std::malloc(rhs.len_ == 0 ? 1 : rhs.len_);
            if (mem) {
                if (rhs.len_ > 0) std::memcpy(mem, rhs.data_, rhs.len_);
                data_ = mem;
                len_ = rhs.len_;
            }
        }
    }

    fortran_char(fortran_char&& rhs) noexcept
#ifdef F2C_ABI_IFORT
        : data_(rhs.data_), len_(rhs.len_)
#else
        : len_(rhs.len_), data_(rhs.data_)
#endif
    {
        rhs.data_ = nullptr;
        rhs.len_ = 0;
    }

    // ``char_component_ref`` derives from ``fortran_char`` as a non-owning
    // view adapter over split derived-type record fields, committing changes
    // back on destruction.  A prvalue adapter (``char_component_ref(r.c,
    // r._c_length)``) must therefore deep-copy rather than bind to
    // ``fortran_char&&`` and steal the record's storage.
    fortran_char(const char_component_ref& rhs);
    fortran_char(char_component_ref&& rhs);

    // ALLOCATE(CHARACTER(LEN=n) :: var) — set the declared length.  Content
    // is undefined after ALLOCATE; space-fill so LEN_TRIM()/TRIM() behave
    // like an empty string (Fortran's space-padding convention), matching
    // fstring_dyn::resize.
    //
    // Returns the Fortran allocation STATUS, like every other entry point an
    // ALLOCATE statement reaches (``arr::resize``, ``fortran_array::resize``):
    // the statement assigns this return value to its STAT variable, so a void
    // entry point does not compile there — ``ios = (guard, s.resize(4))``
    // would be a void comma expression assigned to an int.
    //
    // ``fortran_char`` is the ALLOCATABLE form: a deferred-length CHARACTER
    // POINTER is ``f2c::scalar_ptr<f2c::fstring_dyn>`` (type_mapping), so
    // every ALLOCATE that reaches this entry point allocates an ALLOCATABLE
    // and the already-allocated ERROR CONDITION below (F2018 7.5.6.3)
    // applies: under STAT= the variable's own state decides it, the stat
    // variable takes the reference compiler's POSITIVE value and NOTHING
    // ELSE CHANGES — the declared length and the content stay exactly as the
    // earlier ALLOCATE left them (measured: gfortran 13 → 5014, ifx 2021 →
    // 151, content unchanged).  Without STAT= the historical permissive
    // re-allocation stands, exactly as ``arr::resize`` keeps it: a no-STAT
    // re-ALLOCATE is an error condition either way, and keeping the
    // descriptor consistent beats aborting a converted program.  See
    // ``alloc_stat_scope`` (array_v2.h) for how the statement's STAT=
    // reaches here.
    int resize(size_t n) {
        if (alloc_stat_has_stat && data_ != nullptr)
            return alloc_stat_already_allocated;
        void* mem = std::realloc(data_, n == 0 ? 1 : n);
        if (n > 0 && !mem) return 1;   // OOM: keep previous state (no throw)
        data_ = mem;
        len_ = n;
        if (data_) std::memset(data_, ' ', n);
        return 0;
    }

    // ALLOCATE(s, SOURCE=/MOLD=): size to the operand's LENGTH — the shape of
    // a CHARACTER object.  The member ``f2c::resize_like`` forwards to; see
    // its definition below for why the descriptor owes this entry point and
    // what answers the length.
    template<typename A> int resize_like(const A& a);

    // DEALLOCATE var — release storage and reset to the unallocated state.
    // Mirrors native gfortran's module-variable DEALLOCATE in the part
    // that is observable to correct programs: ``data_`` is nulled (so
    // ``allocated()`` — native and f2c::allocated below — report false).
    // ``len_`` is left as-is; gfortran itself may or may not clear ``len``
    // depending on the code path (see the class layout note above), but
    // since allocated() reads only ``data_`` the difference is invisible
    // to correct programs, so not reproducing the len-clear is safe.
    // Returns the Fortran status the DEALLOCATE statement reports through
    // ``STAT=`` (F2018 9.7.3.3): nonzero when the object held no storage.
    int deallocate() {
        const bool was = (data_ != nullptr);
        if (data_) std::free(data_);
        data_ = nullptr;
        return was ? 0 : 1;
    }

    // ``ALLOCATE(x)`` where *x* has the ALLOCATABLE attribute — the entry
    // point the ALLOCATE statement selects from the DECLARATION's attribute
    // (``lowering.stmt_hir``) for every scalar descriptor, so a type that
    // offers only ``resize`` cannot serve an ALLOCATABLE declaration.
    //
    // The rule is F2018 7.5.6.3: a re-ALLOCATE of an object that already
    // holds storage IS an error condition, reported through STAT= and
    // leaving the object exactly as it was.  ``resize(n)`` above already
    // carries it for the ALLOCATABLE case (the only form this descriptor
    // represents — a deferred-length POINTER is
    // ``scalar_ptr<fstring_dyn>``, see ``type_mapping``), so this only
    // states the same rule at the entry point the STATEMENT names.  The
    // three scalar descriptors must agree about which entry points exist
    // (``scalar_ptr::resize_alloc``, ``class_desc::resize_alloc``).
    //
    // Without it the declaration ``character(len=n), allocatable :: x``
    // emitted ``x.resize_alloc()`` against a type that had no such member
    // (measured: gap_dg_allocatable_scalar_12).
    int resize_alloc() {
        if (alloc_stat_has_stat && data_ != nullptr)
            return alloc_stat_already_allocated;
        return resize(len_);
    }

    // LEN() — current declared length
    size_t len() const { return len_; }
    size_t size() const { return len_; }
    size_t capacity() const { return len_; }

    // LEN_TRIM() — length without trailing spaces
    size_t len_trim() const {
        size_t i = len_;
        const char* d = static_cast<const char*>(data_);
        while (i > 0 && d && d[i - 1] == ' ') i--;
        return i;
    }

    // TRIM() — trimmed copy (std::string, matching f2c::trim(fstring<N>))
    std::string trim() const {
        const char* d = static_cast<const char*>(data_);
        return std::string(d ? d : "", len_trim());
    }

    const char* data() const { return static_cast<const char*>(data_); }
    char* data() { return static_cast<char*>(data_); }

    // 1-based indexing (Fortran convention)
    char& operator()(size_t i) { return static_cast<char*>(data_)[i - 1]; }

    // Section notation s({lo, hi}) — the Fortran s(lo:hi), read+write.
    substr_proxy<fortran_char> operator()(std::initializer_list<int> il) {
        size_t lo, hi; substr_bounds(il, len_, lo, hi);
        return substr_proxy<fortran_char>(*this, lo, hi);
    }
    char operator()(size_t i) const { return static_cast<const char*>(data_)[i - 1]; }

    // 0-based indexing (generated-code compatibility)
    char& flat_elem(size_t i) { return static_cast<char*>(data_)[i]; }
    char flat_elem(size_t i) const { return static_cast<const char*>(data_)[i]; }

    // Substring: s(i:j) — 1-based, inclusive
    std::string substr(size_t i, size_t j) const {
        if (i < 1) i = 1;
        if (j > len_) j = len_;
        if (i > j) return "";
        return std::string(data() + (i - 1), j - i + 1);
    }

    // s(i:) — from i to end
    std::string substr_from(size_t i) const {
        return substr(i, len_);
    }

    // ── Fortran assignment: copy src at the source's length ──

    // ALLOCATABLE descriptor semantics (F2018 10.2.1.3): an intrinsic
    // assignment to an allocatable CHARACTER (re)allocates it TO THE
    // SOURCE'S LENGTH — unlike a fixed-length CHARACTER, which pads or
    // truncates to its own declared width.  Measured against gfortran:
    // ``character(:), allocatable :: s`` assigned 'ab' then 'abcde' reports
    // LEN 2 then 5; an unallocated one assigned 'x' reports LEN 1 and
    // ALLOCATED() == .TRUE.  Truncating/padding to the CURRENT length only
    // would answer 2 for the second assignment, and leave the unallocated
    // case empty.
    //
    // (This type is only ever the deferred-length ALLOCATABLE descriptor —
    // a POINTER is wrapped by the F90 pointer path — so the reallocation
    // rule applies unconditionally.)
    void assign(const char* s, size_t n) {
        // Snapshot when s aliases [data_, data_ + len_) because resize(n) may
        // realloc/free data_ and space-fill it before copying.
        if (s && data_ && n > 0 &&
            s >= static_cast<const char*>(data_) &&
            s < static_cast<const char*>(data_) + len_) {
            std::string tmp(s, n);
            if (len_ != n) resize(n);
            if (data_) std::memcpy(data_, tmp.data(), n);
            return;
        }
        if (len_ != n || !data_) resize(n);
        if (n > 0 && data_ && s) std::memcpy(data_, s, n);
    }

    template<size_t M>
    fortran_char& operator=(const fstring<M>& rhs) {
        assign(rhs.data(), rhs.capacity());
        return *this;
    }

    fortran_char& operator=(const fstring_view& rhs) {
        assign(rhs.data(), rhs.len());
        return *this;
    }

    fortran_char& operator=(const char* s) {
        assign(s, s ? std::strlen(s) : 0);
        return *this;
    }

    fortran_char& operator=(const std::string& s) {
        assign(s.data(), s.size());
        return *this;
    }

    fortran_char& operator=(char c) {
        if (len_ > 0 && data_) {
            std::memset(data_, ' ', len_);
            static_cast<char*>(data_)[0] = c;
        }
        return *this;
    }

    // Cross-type assignment (module var = local fstring_dyn and vice versa)
    fortran_char& operator=(const fstring_dyn& rhs) {
        assign(rhs.data(), rhs.len());
        return *this;
    }

    fortran_char& operator=(const fortran_char& rhs) {
        if (this != &rhs) {
            if (rhs.data_ != nullptr) {
                assign(rhs.data(), rhs.len_);
            } else {
                deallocate();
                len_ = 0;
            }
        }
        return *this;
    }

    fortran_char& operator=(fortran_char&& rhs) noexcept {
        if (this != &rhs) {
            deallocate();
            data_ = rhs.data_;
            len_ = rhs.len_;
            rhs.data_ = nullptr;
            rhs.len_ = 0;
        }
        return *this;
    }

    // Deep-copy rather than move-steal from a ``char_component_ref`` view
    // adapter (see the matching constructors above).
    fortran_char& operator=(const char_component_ref& rhs);
    fortran_char& operator=(char_component_ref&& rhs);

    template<typename S>
    fortran_char& operator=(const substr_proxy<S>& rhs) {
        assign(rhs.data(), rhs.size());
        return *this;
    }

    // ── Pointer association: ``p => target`` (F2018 10.2.2) ──
    void bind_to(const fstring_view& t) { data_ = const_cast<char*>(t.data()); len_ = t.len(); }
    template<size_t M>
    void bind_to(const fstring<M>& t) {
        data_ = const_cast<char*>(t.data()); len_ = M;
    }
    void bind_to(const fstring_dyn& t) {
        data_ = const_cast<char*>(t.data()); len_ = t.len();
    }
    void bind_to(const fortran_char& t) {
        data_ = const_cast<char*>(t.data()); len_ = t.len_;
    }
    void bind_to(const std::string& t) {
        data_ = t.empty() ? nullptr : const_cast<char*>(&t[0]); len_ = t.size();
    }
    template<typename A>
    void bind_address(const A& t) { data_ = const_cast<char*>(t.data()); }

    // ── Substring assignment: s(lo:hi) = src ──

    void write_substr(size_t lo, size_t hi, const char* src) {
        if (!src) return;
        write_substr(lo, hi, src, std::strlen(src));
    }

    void write_substr(size_t lo, size_t hi, char c) {
        write_substr(lo, hi, &c, 1);
    }

    void write_substr(size_t lo, size_t hi, const char* src, size_t src_len) {
        if (!src || !data_) return;
        if (lo < 1) lo = 1;
        if (hi > len_) hi = len_;
        if (lo > hi) return;
        size_t range = hi - lo + 1;
        size_t copy = src_len < range ? src_len : range;
        std::memmove(static_cast<char*>(data_) + (lo - 1), src, copy);
        if (copy < range)
            std::memset(static_cast<char*>(data_) + (lo - 1) + copy, ' ', range - copy);
    }

    template<size_t M>
    void write_substr(size_t lo, size_t hi, const fstring<M>& other) {
        write_substr(lo, hi, other.data(), other.capacity());
    }

    void write_substr(size_t lo, size_t hi, const std::string& s) {
        write_substr(lo, hi, s.data(), s.size());
    }

    void write_substr(size_t lo, size_t hi, const fstring_view& other) {
        write_substr(lo, hi, other.data(), other.len());
    }

    // ── Fortran lexical comparison (space-padded) ──

    bool operator==(const fortran_char& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   rhs.data() ? rhs.data() : "", rhs.len_) == 0;
    }
    bool operator!=(const fortran_char& rhs) const { return !(*this == rhs); }
    bool operator<(const fortran_char& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   rhs.data() ? rhs.data() : "", rhs.len_) < 0;
    }
    bool operator<=(const fortran_char& rhs) const { return !(rhs < *this); }
    bool operator>(const fortran_char& rhs) const { return rhs < *this; }
    bool operator>=(const fortran_char& rhs) const { return !(*this < rhs); }

    // Comparison against a C string / single char / fstring / fstring_view.
    //
    // These overloads are NOT sugar: without them ``s == 'hello'`` falls back
    // to the implicit ``operator const char*()`` and the built-in POINTER
    // comparison, which compares two addresses and is therefore always false
    // — a silent wrong branch, not a compile error.  It bites hardest here
    // because the descriptor's buffer is sized to the DATA (memcpy of exactly
    // len_ bytes) and is not NUL-terminated, so a byte-wise comparison could
    // not be correct either.  Same defect class as
    // gap_fstring_dyn_literal_cmp, which is why ``fstring_dyn`` above carries
    // the identical family; ``fortran_char`` needs it for the same reason.
    //
    // Fortran lexical comparison is space-padded to the longer operand, which
    // ``fortran_str_compare`` implements.
    bool operator==(const char* s) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   s ? s : "", s ? std::strlen(s) : 0) == 0;
    }
    bool operator!=(const char* s) const { return !(*this == s); }
    bool operator<(const char* s) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   s ? s : "", s ? std::strlen(s) : 0) < 0;
    }
    bool operator<=(const char* s) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   s ? s : "", s ? std::strlen(s) : 0) <= 0;
    }
    bool operator>(const char* s) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   s ? s : "", s ? std::strlen(s) : 0) > 0;
    }
    bool operator>=(const char* s) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   s ? s : "", s ? std::strlen(s) : 0) >= 0;
    }

    bool operator==(char c) const {
        return fortran_str_compare(data() ? data() : "", len_, &c, 1) == 0;
    }
    bool operator!=(char c) const { return !(*this == c); }
    bool operator<(char c) const {
        return fortran_str_compare(data() ? data() : "", len_, &c, 1) < 0;
    }
    bool operator<=(char c) const {
        return fortran_str_compare(data() ? data() : "", len_, &c, 1) <= 0;
    }
    bool operator>(char c) const {
        return fortran_str_compare(data() ? data() : "", len_, &c, 1) > 0;
    }
    bool operator>=(char c) const {
        return fortran_str_compare(data() ? data() : "", len_, &c, 1) >= 0;
    }

    // ``const char*`` on the LEFT (``'hello' == s``): the member operators
    // above only cover the descriptor being the left operand.  Defined as
    // friends so the derived-to-base ``const char*`` conversion applies to
    // the LEFT operand at all — a non-member overload would be found only by
    // ADL, and ``const char*`` has no associated namespace to search.
    friend bool operator==(const char* s, const fortran_char& c) { return c == s; }
    friend bool operator!=(const char* s, const fortran_char& c) { return c != s; }
    friend bool operator<(const char* s, const fortran_char& c) {
        return fortran_str_compare(s ? s : "", s ? std::strlen(s) : 0,
                                   c.data() ? c.data() : "", c.len_) < 0;
    }
    friend bool operator<=(const char* s, const fortran_char& c) { return !(c < s); }
    friend bool operator>(const char* s, const fortran_char& c) { return c < s; }
    friend bool operator>=(const char* s, const fortran_char& c) { return !(c < s); }

    // Compare with a fixed-length or assumed-length CHARACTER, using the
    // other operand's own length rather than the implicit const char*
    // conversion (strlen over the descriptor's non-NUL-terminated buffer is
    // undefined behaviour).
    template<size_t M>
    bool operator==(const fstring<M>& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   rhs.data(), M) == 0;
    }
    template<size_t M>
    bool operator!=(const fstring<M>& rhs) const { return !(*this == rhs); }

    bool operator==(const fstring_view& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   rhs.data(), rhs.len()) == 0;
    }
    bool operator!=(const fstring_view& rhs) const { return !(*this == rhs); }
    friend bool operator==(const fstring_view& lhs, const fortran_char& rhs) { return rhs == lhs; }
    friend bool operator!=(const fstring_view& lhs, const fortran_char& rhs) { return rhs != lhs; }
    friend bool operator<(const fstring_view& lhs, const fortran_char& rhs) {
        return fortran_str_compare(lhs.data(), lhs.len(), rhs.data() ? rhs.data() : "", rhs.len_) < 0;
    }
    friend bool operator<=(const fstring_view& lhs, const fortran_char& rhs) {
        return fortran_str_compare(lhs.data(), lhs.len(), rhs.data() ? rhs.data() : "", rhs.len_) <= 0;
    }
    friend bool operator>(const fstring_view& lhs, const fortran_char& rhs) {
        return fortran_str_compare(lhs.data(), lhs.len(), rhs.data() ? rhs.data() : "", rhs.len_) > 0;
    }
    friend bool operator>=(const fstring_view& lhs, const fortran_char& rhs) {
        return fortran_str_compare(lhs.data(), lhs.len(), rhs.data() ? rhs.data() : "", rhs.len_) >= 0;
    }

    template<size_t M>
    friend bool operator==(const fstring<M>& lhs, const fortran_char& rhs) { return rhs == lhs; }
    template<size_t M>
    friend bool operator!=(const fstring<M>& lhs, const fortran_char& rhs) { return rhs != lhs; }

    bool operator==(const fstring_dyn& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_, rhs.data(), rhs.len()) == 0;
    }
    bool operator!=(const fstring_dyn& rhs) const { return !(*this == rhs); }
    friend bool operator==(const fstring_dyn& lhs, const fortran_char& rhs) { return rhs == lhs; }
    friend bool operator!=(const fstring_dyn& lhs, const fortran_char& rhs) { return rhs != lhs; }

    bool operator==(const std::string& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_, rhs.data(), rhs.size()) == 0;
    }
    bool operator!=(const std::string& rhs) const { return !(*this == rhs); }
    friend bool operator==(const std::string& lhs, const fortran_char& rhs) { return rhs == lhs; }
    friend bool operator!=(const std::string& lhs, const fortran_char& rhs) { return rhs != lhs; }

    template<typename S>
    bool operator==(const substr_proxy<S>& rhs) const {
        return fortran_str_compare(data() ? data() : "", len_,
                                   rhs.data(), rhs.size()) == 0;
    }
    template<typename S>
    bool operator!=(const substr_proxy<S>& rhs) const { return !(*this == rhs); }
    template<typename S>
    friend bool operator==(const substr_proxy<S>& lhs, const fortran_char& rhs) {
        return rhs == lhs;
    }
    template<typename S>
    friend bool operator!=(const substr_proxy<S>& lhs, const fortran_char& rhs) {
        return !(rhs == lhs);
    }

    // ── Concatenation: s1 // s2 ──
    // The std::string operands need explicit overloads.  <string>'s own
    // operator+(const char*, const std::string&) is a TEMPLATE, and template
    // argument deduction does not apply a user-defined conversion, so the
    // implicit const char* below never makes it a candidate and
    // ``fortran_char + std::string`` has no match (measured:
    // gap_char_retbuf_concat_call_argument).  Mirrors fstring's set.
    friend std::string operator+(const fortran_char& a, const std::string& b) {
        std::string result(a.data() ? a.data() : "", a.size());
        result += b;
        return result;
    }
    friend std::string operator+(const std::string& a, const fortran_char& b) {
        std::string result(a);
        result.append(b.data() ? b.data() : "", b.size());
        return result;
    }

    // Implicit conversion to const char* (for passing to C functions)
    operator const char*() const { return data() ? data() : ""; }
};

// ═══════════════════════════════════════════════════════════════════
//  A deferred-length ALLOCATABLE CHARACTER COMPONENT — its RECORD STORAGE
//  and the adapter that binds the split fields back to ``fortran_char``.
//
//  A MODULE VARIABLE of this type is a plain {data,len} descriptor
//  (``fortran_char`` above, split into two linker symbols by gfortran).  A
//  COMPONENT of a derived type is stored differently by BOTH reference
//  compilers, and the difference is a record-layout fact, not an alforce
//  choice: the DATA pointer sits at the component's declared position, and
//  the LENGTH is hoisted OUT of the component into a hidden word at the end
//  of the record (gfortran names it ``_<comp>_length``; see
//  gcc/fortran/resolve.cc ``resolve_fl_derived0``).
//
//    type :: t; character(len=:), allocatable :: c; integer :: i; end type
//    gfortran: { data@0, i@8, len@16 }   sizeof=24
//    ifx     : { descriptor@0 (48B), i@48 }   sizeof=56
//
//  So a component CANNOT be modelled as an inline ``fortran_char``: that
//  would put the integer at offset 16 in gfortran's record (where the hidden
//  length lives), and a converted write to ``t%i`` would land in the length
//  word of a record native Fortran allocated — the defect this adapter
//  exists to remove (gap_derived_deferred_char_component_layout).
//
//  ``char_component_storage`` is that record storage, byte-for-byte:
//    * gfortran — ONE data pointer; the record carries a sibling length word
//      the emitter places at the END of the struct (after every declared
//      component), which is where gfortran puts it.
//    * ifx      — the same 48-byte rank-0 descriptor the deferred-length
//      CHARACTER RESULT slot carries (``f2c_call_helpers.h``): base address,
//      element length, and the flags word whose low bit says "allocated".
//
//  ``char_component_ref`` is the adapter every generated access goes through
//  (``f2c::char_component_ref(t.c, t._c_length)``).  It DERIVES from
//  ``fortran_char`` so the whole CHARACTER surface — assignment, comparison,
//  concatenation, LEN/LEN_TRIM, TRIM, substring read/write, ALLOCATED,
//  RESIZE, DEALLOCATE, ``resize_like``, the free ``len``/``allocated``/
//  ``target_object`` overload sets — is inherited unchanged, and its
//  constructor snapshots the split fields in and its destructor commits them
//  back.  The generated expression is therefore exactly the object it used
//  to be, with the storage split the compiler demands.
// ═══════════════════════════════════════════════════════════════════
#ifdef F2C_ABI_IFORT
struct char_component_storage {
    void*      base_addr = nullptr;   // character storage; null = unallocated
    size_t     elem_len  = 0;         // declared character length
    ptrdiff_t  reserved0 = 0;
    ptrdiff_t  flags     = 0x80;      // bit 0 = "allocated", matching ifx
    ptrdiff_t  rank      = 0;
    ptrdiff_t  reserved1 = 0;
};
static_assert(sizeof(char_component_storage) == 48,
              "Intel rank-0 allocatable CHARACTER component descriptor must be 48 bytes");
#else
// gfortran stores only the DATA pointer inline; the LENGTH is a sibling word
// the emitter declares at the end of the record, so this storage holds one
// field and the adapter takes the length by reference.
struct char_component_storage {
    void* data = nullptr;
};
#endif

class char_component_ref : public fortran_char {
public:
    // ONE constructor signature for both ABIs, so a generated access is
    // spelled ``char_component_ref(rec.member, rec._member_length)`` and the
    // SAME text compiles either way.  gfortran reads/writes the split
    // {data, length}; ifx reads its inline descriptor and IGNORES the length
    // argument — a static word in that ABI (see the emitter) that adds no
    // bytes to the record, which is why its parameter is by VALUE (a
    // ``static constexpr`` cannot bind a ``size_t&``).
#ifdef F2C_ABI_IFORT
    explicit char_component_ref(char_component_storage& s, size_t l) {
        (void)l;
        slot_ = &s; commit_on_destroy_ = true;
        data_ = s.base_addr;
        len_  = s.elem_len;
        sync_snapshot();
    }
#else
    explicit char_component_ref(char_component_storage& s, size_t& l)
        : d_(&s.data), l_(&l), commit_on_destroy_(true) {
        data_ = s.data;
        len_  = l;
        sync_snapshot();
    }
#endif
    // A const record (a READ of an INTENT(IN) dummy's component) snapshots
    // the fields and never commits: it holds no slots, so no write can reach
    // a const object.
    char_component_ref(const char_component_storage& s, size_t l)
#ifdef F2C_ABI_IFORT
        : slot_(nullptr), commit_on_destroy_(false) {
        (void)l;
        data_ = s.base_addr;
        len_  = s.elem_len;
        sync_snapshot();
    }
#else
        : d_(nullptr), l_(nullptr), commit_on_destroy_(false) {
        data_ = s.data;
        len_  = l;
        sync_snapshot();
    }
#endif

    // Copy/move construct a second VIEW of the same record fields: the slots
    // are carried so a mutation performed through the copy still reaches the
    // record.  They do NOT commit on destruction — the copy was taken BEFORE
    // any mutation the original may still make, so publishing it later could
    // write a stale pair back.  What makes an in-place mutation (a callee
    // writing through a materialized ``fortran_char&``) reach the record is
    // the DESTRUCTOR below, which commits only when the value actually
    // changed since construction (``commit_on_destroy_`` + snapshot).
    //
    // Both are SHALLOW: they copy the (data, length) pair and never own
    // storage.  ``fortran_char``'s own copy constructor would deep-copy the
    // buffer; a later DEALLOCATE would then free that duplicate while the
    // record kept the original — a leak plus a wrong free.
    char_component_ref(const char_component_ref& rhs)
        : fortran_char(), commit_on_destroy_(false) {
        data_ = rhs.data_;
        len_  = rhs.len_;
#ifdef F2C_ABI_IFORT
        slot_ = rhs.slot_;
#else
        d_ = rhs.d_;
        l_ = rhs.l_;
#endif
        sync_snapshot();
    }
    char_component_ref(char_component_ref&& rhs) noexcept
        : fortran_char(), commit_on_destroy_(false) {
        data_ = rhs.data_;
        len_  = rhs.len_;
#ifdef F2C_ABI_IFORT
        slot_ = rhs.slot_;
#else
        d_ = rhs.d_;
        l_ = rhs.l_;
#endif
        sync_snapshot();
    }

    // Publish an IN-PLACE mutation back to the record.  A value can change
    // without going through an adapter member — a callee that receives the
    // adapter as a ``fortran_char&`` (a deferred-length CHARACTER dummy)
    // assigns the base sub-object directly.  Committing at destruction is
    // what carries that write home.  Guarded by a snapshot so an UNTOUCHED
    // adapter (the common read case, and every by-value helper copy) writes
    // nothing.
    ~char_component_ref() {
        if (commit_on_destroy_ && (data_ != snap_data_ || len_ != snap_len_))
            commit();
    }

    // ── Assignment (the Fortran component assignment) ──
    // Each form routes to ``fortran_char``'s own rule — aliasing, source-
    // length reallocation and all — then publishes the resulting descriptor
    // to the record fields.  The base's assignment operators are NOT pulled
    // in with ``using``: that would leave two identical-parameter overloads
    // in the set (the base's and the one below), which is ambiguous for an
    // ``fstring<M>`` actual.  Every form the generated code assigns from is
    // therefore stated here explicitly.
    char_component_ref& operator=(const fortran_char& rhs) {
        fortran_char::operator=(rhs); commit(); return *this;
    }
    char_component_ref& operator=(const char_component_ref& rhs) {
        fortran_char::operator=(static_cast<const fortran_char&>(rhs));
        commit();
        return *this;
    }
    char_component_ref& operator=(char_component_ref&& rhs) {
        fortran_char::operator=(static_cast<const fortran_char&>(rhs));
        commit();
        return *this;
    }
    template<size_t M>
    char_component_ref& operator=(const fstring<M>& rhs) {
        fortran_char::operator=(rhs); commit(); return *this;
    }
    char_component_ref& operator=(const fstring_view& rhs) {
        fortran_char::operator=(rhs); commit(); return *this;
    }
    char_component_ref& operator=(const char* s) {
        fortran_char::operator=(s); commit(); return *this;
    }
    char_component_ref& operator=(const std::string& s) {
        fortran_char::operator=(s); commit(); return *this;
    }
    char_component_ref& operator=(char c) {
        fortran_char::operator=(c); commit(); return *this;
    }
    char_component_ref& operator=(const fstring_dyn& s) {
        fortran_char::operator=(s); commit(); return *this;
    }
    template<typename S>
    char_component_ref& operator=(const substr_proxy<S>& s) {
        fortran_char::operator=(s); commit(); return *this;
    }

    // ── Mutating descriptor operations ──
    // Same signatures and return types the ALLOCATE / DEALLOCATE / substring
    // statements expect; each commits after the inherited operation.
    int resize(size_t n) {
        const int r = fortran_char::resize(n); commit(); return r;
    }
    int resize_alloc() {
        const int r = fortran_char::resize_alloc(); commit(); return r;
    }
    int deallocate() {
        const int r = fortran_char::deallocate(); commit(); return r;
    }
    template<typename A>
    int resize_like(const A& a) {
        const int r = fortran_char::resize_like(a); commit(); return r;
    }
    void write_substr(size_t lo, size_t hi, const char* src) {
        fortran_char::write_substr(lo, hi, src); commit();
    }
    void write_substr(size_t lo, size_t hi, char c) {
        fortran_char::write_substr(lo, hi, c); commit();
    }
    void write_substr(size_t lo, size_t hi, const char* src, size_t src_len) {
        fortran_char::write_substr(lo, hi, src, src_len); commit();
    }
    template<size_t M>
    void write_substr(size_t lo, size_t hi, const fstring<M>& other) {
        fortran_char::write_substr(lo, hi, other); commit();
    }
    void write_substr(size_t lo, size_t hi, const std::string& s) {
        fortran_char::write_substr(lo, hi, s); commit();
    }
    void write_substr(size_t lo, size_t hi, const fstring_view& other) {
        fortran_char::write_substr(lo, hi, other); commit();
    }
    void bind_to(const fstring_view& t) {
        fortran_char::bind_to(t); commit();
    }
    template<size_t M>
    void bind_to(const fstring<M>& t) {
        fortran_char::bind_to(t); commit();
    }
    void bind_to(const fstring_dyn& t) {
        fortran_char::bind_to(t); commit();
    }
    void bind_to(const fortran_char& t) {
        fortran_char::bind_to(t); commit();
    }
    void bind_to(const std::string& t) {
        fortran_char::bind_to(t); commit();
    }
    template<typename A>
    void bind_address(const A& t) {
        fortran_char::bind_address(t); commit();
    }

    // ── Substring READ of a component ──
    // ``s(lo:hi)`` of a deferred-length component yields a value of length
    // ``hi-lo+1`` (F2018 9.4.2); the base's member states that rule, so this
    // only renames the call.  (A substring WRITE is ``write_substr`` below.)
    std::string substr(size_t i, size_t j) const {
        return fortran_char::substr(i, j);
    }
    std::string substr_from(size_t i) const {
        return fortran_char::substr_from(i);
    }

    // Publish this adapter's descriptor to the record fields it views.
    void commit() {
        sync_snapshot();
#ifdef F2C_ABI_IFORT
        if (slot_ == nullptr) return;
        slot_->base_addr = data_;
        slot_->elem_len  = len_;
        if (data_ != nullptr) slot_->flags |= 1;
        else slot_->flags &= ~static_cast<ptrdiff_t>(1);
#else
        if (d_ == nullptr) return;
        *d_ = data_;
        *l_ = len_;
#endif
    }

    // Record the current (data, length) as the value already at the record,
    // so the destructor can tell an in-place mutation from an untouched view.
    void sync_snapshot() {
        snap_data_ = data_;
        snap_len_  = len_;
    }

private:
#ifdef F2C_ABI_IFORT
    char_component_storage* slot_;
#else
    void** d_;
    size_t* l_;
#endif
    bool commit_on_destroy_;
    const void* snap_data_ = nullptr;
    size_t snap_len_ = 0;
};

// Out-of-line definitions for ``fortran_char``'s ``char_component_ref``
// overloads (deferred until the adapter is complete so the derived-to-base
// cast is valid).  Always route through the deep-copying ``const
// fortran_char&`` path so a prvalue adapter never steals the record's buffer.
inline fortran_char::fortran_char(const char_component_ref& rhs)
    : fortran_char(static_cast<const fortran_char&>(rhs)) {}

inline fortran_char::fortran_char(char_component_ref&& rhs)
    : fortran_char(static_cast<const fortran_char&>(rhs)) {}

inline fortran_char& fortran_char::operator=(const char_component_ref& rhs) {
    return operator=(static_cast<const fortran_char&>(rhs));
}

inline fortran_char& fortran_char::operator=(char_component_ref&& rhs) {
    return operator=(static_cast<const fortran_char&>(rhs));
}

// ``resize_like`` for a component: the free function the ALLOCATE(f, MOLD=)
// path spells.  A member forwarder cannot be inherited by value (the adapter
// is passed by value through the free function), so it is stated here, and
// it delegates to the member so the length rule stays one statement.
template<typename A>
inline int resize_like(char_component_ref dst, const A& a) {
    return dst.resize_like(a);
}

// ── fstring_view::bind_to — pointer association of a CHARACTER pointer ──
// Deferred here because both containers are complete only now.  Each takes
// the TARGET's own extent: the pointer's LEN parameter becomes the target's
// (F2018 7.4.4.2), which is the whole point of the association.
template<size_t N>
inline fstring<N>::fstring(const fstring_view& v) {
    std::memset(data_, ' ', N);
    size_t copy = v.len() < N ? v.len() : N;
    if (copy) std::memcpy(data_, v.data(), copy);
}
template<size_t N>
inline fstring<N>::fstring(const fstring_dyn& v) {
    std::memset(data_, ' ', N);
    size_t copy = v.len() < N ? v.len() : N;
    if (copy) std::memcpy(data_, v.data(), copy);
}
template<size_t N>
inline fstring<N>& fstring<N>::operator=(const fstring_dyn& v) {
    std::memset(data_, ' ', N);
    size_t copy = v.len() < N ? v.len() : N;
    if (copy) std::memcpy(data_, v.data(), copy);
    return *this;
}
template<size_t N>
inline fstring<N>& fstring<N>::operator=(const fortran_char& other) {
    std::memset(data_, ' ', N);
    size_t copy = other.len() < N ? other.len() : N;
    if (copy > 0 && other.data()) std::memcpy(data_, other.data(), copy);
    return *this;
}
inline void fstring_view::bind_to(const fstring_dyn& t) {
    data_ = const_cast<char*>(t.data()); len_ = t.len();
}
inline void fstring_view::bind_to(const fortran_char& t) {
    data_ = const_cast<char*>(t.data()); len_ = t.len();
}

// ── f2c::char_assoc — a deferred-length CHARACTER pointer's association ──
//
// ``character(:), pointer :: p => target`` declares an ASSOCIATION (F2018
// R742/R805), not a value: p's length parameter becomes the TARGET's and its
// data pointer designates the target's storage (7.4.4.2).  A LOCAL pointer
// states that with ``bind_to`` above (its C++ object is the
// ``fstring_view``).  A MODULE variable's declaration is a static
// DEFINITION, where no member call can appear, so the definition
// initializes from this helper's result instead — the association must
// exist before the first statement of the program that uses the module.
//
// The target family is the one ``fstring_view::bind_to`` already enumerates:
// that overload set is the authority for "how long is this CHARACTER
// target", so no second list of target types is written here.
template<typename S>
inline fortran_char char_assoc(const S& t) {
    fstring_view v;
    v.bind_to(t);
    fortran_char r;
    r.len_ = v.len();
    r.data_ = const_cast<char*>(v.data());
    return r;
}

// ALLOCATE / DEALLOCATE on a CHARACTER POINTER.  ``alloc_stat_has_stat`` and
// ``alloc_stat_already_allocated`` are the ALLOCATE statement's own STAT=
// scope state (array_v2.h); the already-allocated ERROR CONDITION is
// F2018 7.5.6.3 and is reported the same way every other descriptor reports
// it.
inline int fstring_view::resize() {
    if (alloc_stat_has_stat && data_ != nullptr)
        return alloc_stat_already_allocated;
    const size_t n = len_ ? len_ : 1;
    char* fresh = static_cast<char*>(std::malloc(n));
    if (!fresh) return 1;
    std::memset(fresh, ' ', n);
    release_owned();
    data_ = fresh; owned_ = fresh;
    return 0;
}
inline int fstring_view::resize(size_t n) {
    if (alloc_stat_has_stat && data_ != nullptr)
        return alloc_stat_already_allocated;
    char* fresh = static_cast<char*>(std::malloc(n ? n : 1));
    if (!fresh) return 1;
    std::memset(fresh, ' ', n);
    release_owned();
    data_ = fresh; len_ = n; owned_ = fresh;
    return 0;
}
// ALLOCATE(CHARACTER(LEN*) :: p) where p is a POINTER: the previous target
// stays allocated (F2018 9.7.1), so unlike ``resize`` above this neither
// reports the already-allocated condition nor releases the old bytes.
inline int fstring_view::resize_ptr(size_t n) {
    if (n > 0) len_ = n;
    const size_t sz = len_ ? len_ : 1;
    char* fresh = static_cast<char*>(std::malloc(sz));
    if (!fresh) return 1;
    std::memset(fresh, ' ', sz);
    data_ = fresh; owned_ = fresh;
    return 0;
}
inline int fstring_view::deallocate() {
    const bool was = (data_ != nullptr);
    release_owned();
    data_ = nullptr;
    return was ? 0 : 1;
}
inline void fstring_view::release_owned() {
    if (owned_) { std::free(owned_); owned_ = nullptr; }
}

// ── ALLOCATED of a deferred-length CHARACTER scalar ──
// An ALLOCATABLE CHARACTER dummy is bound as an ``fstring_view``, and its
// DEALLOCATE above states "unallocated" as a null data pointer — so
// ALLOCATED asks the same field the deallocation writes, which is what the
// callee's ``IF (ALLOCATED(x))`` reads (measured:
// gap_dg_allocatable_scalar_12).
inline f2c_l4 allocated(const fstring_view& v) {
    return f2c_l4(v.data() != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── Substring of a CHARACTER VALUE (F2018 9.4.2) ──
//
// ``'abcdef'(i:i)``, ``(a//b)(1:3)``, ``f(x)(2:)``: the parent of the
// substring is not a designator, so the result is a NEW CHARACTER value of
// length ``hi - lo + 1`` (ends included, 1-based) rather than a window into
// somebody's storage.  The template lets the ONE lowering spelling serve
// every string class in this header — each states its own ``len()`` and
// ``data()`` — while the ``std::string`` overload covers the ``//`` result.
// Out-of-range bounds follow the section rule: ``lo`` is clamped to 1, ``hi``
// to the value's length, and an empty range yields the empty string (this is
// the read side; a value substring can never be written).

inline std::string substring_value(const std::string& s, int lo, int hi) {
    const int n = static_cast<int>(s.size());
    if (lo < 1) lo = 1;
    if (hi > n) hi = n;
    if (hi < lo) return std::string();
    return s.substr(static_cast<size_t>(lo - 1),
                    static_cast<size_t>(hi - lo + 1));
}

inline std::string substring_from_value(const std::string& s, int lo) {
    return substring_value(s, lo, static_cast<int>(s.size()));
}

// The SCALAR form, constrained to a value whose ``data()`` IS its character
// storage.  Without the constraint an array-shaped operand (whose ``data()``
// yields element objects) was a candidate beside its own element-wise
// overload and the call became ambiguous — the section overload below is
// the one that must answer for those.
template <typename S,
          typename std::enable_if_t<
              std::is_convertible_v<decltype(std::declval<const S&>().data()),
                                    const char*>, int> = 0>
inline std::string substring_value(const S& s, int lo, int hi) {
    const char* p = s.data();
    if (p == nullptr) return std::string();
    const int n = static_cast<int>(s.len());
    if (lo < 1) lo = 1;
    if (hi > n) hi = n;
    if (hi < lo) return std::string();
    return std::string(p + (lo - 1), static_cast<size_t>(hi - lo + 1));
}

template <typename S>
inline std::string substring_from_value(const S& s, int lo) {
    return substring_value(s, lo, static_cast<int>(s.len()));
}

// The substring of an ARRAY of CHARACTER (F2018 9.4.2 — a substring of an
// array is the array of the elements' substrings).  As a list-directed item
// the array's elements follow one another with no separator, so the value is
// their concatenation; the per-element range is the same one the scalar
// helper applies.
template <typename S>
inline std::string substring_value(const arr<S, 1>& a, int lo, int hi) {
    std::string out;
    const int n = static_cast<int>(a.capacity());
    for (int i = 0; i < n; ++i) out += substring_value(a.flat_elem(i), lo, hi);
    return out;
}
template <typename S, int N>
inline std::string substring_value(const arr<S, N>& a, int lo, int hi) {
    std::string out;
    const int n = static_cast<int>(a.capacity());
    for (int i = 0; i < n; ++i) out += substring_value(a.flat_elem(i), lo, hi);
    return out;
}
// The same for a SECTION (``v(1:2)``): a slice-like view is an array too
// (F2018 9.5.3.2), and its elements are reached through its entries.  Each
// entry carries the materialization hook (``to_arr``) every section
// spelling in this runtime shares, so ONE template covers them without
// naming any of the container types (``arr`` itself is excluded: its own
// element is not section-like, and the two overloads above own it).
template <typename S,
          typename std::enable_if_t<
              std::is_class_v<std::decay_t<S>>
              && !std::is_same_v<std::decay_t<S>, std::string>, int> = 0,
          typename = decltype(
              std::declval<const S&>().to_arr().flat_elem(0))>
inline std::string substring_value(const S& v, int lo, int hi) {
    auto av = v.to_arr();
    std::string out;
    const int n = static_cast<int>(av.capacity());
    for (int i = 0; i < n; ++i) out += substring_value(av.flat_elem(i), lo, hi);
    return out;
}

// A CHARACTER literal's length is its number of characters (spaces
// included), so a literal parent enters the helpers above as a view of that
// stated width — a raw ``const char*`` states no length.
inline fstring_view char_value(const char* s, int len) {
    return fstring_view(s, static_cast<size_t>(len < 0 ? 0 : len));
}

// ── Assignment from fstring_view to fstring<N> (Fortran: str = char_star_param) ──

template<size_t N>
inline fstring<N>& assign(fstring<N>& dst, const fstring_view& src) {
    std::memset(dst.data(), ' ', N);
    size_t copy = src.len() < N ? src.len() : N;
    if (copy > 0) std::memcpy(dst.data(), src.data(), copy);
    return dst;
}

// ── Convenience typedefs ──

using char1  = fstring<1>;
using char4  = fstring<4>;
using char8  = fstring<8>;
using char10 = fstring<10>;
using char16 = fstring<16>;
using char32 = fstring<32>;
using char80 = fstring<80>;
using char132 = fstring<132>;

// ── ADJUSTL / ADJUSTR (F90 intrinsics) ──

template<size_t N>
fstring<N> adjustl(const fstring<N>& s) {
    // Left-justify: strip leading spaces, pad right
    fstring<N> result;
    const char* src = s.data();
    size_t i = 0, j = 0;

    // Skip leading spaces
    while (i < N && src[i] == ' ') i++;

    // Copy remaining chars to result
    while (i < N && j < N) {
        result(j + 1) = src[i];  // 1-based write
        i++; j++;
    }
    // Pad trailing positions with spaces
    while (j < N) {
        result(j + 1) = ' ';
        j++;
    }
    return result;
}

template<size_t N>
fstring<N> adjstr(const fstring<N>& s) {
    // Right-justify: strip trailing spaces, pad left
    fstring<N> result;
    size_t lt = s.len_trim();
    size_t offset = N - lt;
    // The leading `offset` positions are PADDING, and Fortran fills padding
    // with blanks.  They used to be left unwritten here — while this file's
    // own default constructor deliberately ZERO-fills (`fstring()`), so the
    // prefix came out as NUL bytes: ADJUSTR('ab') in CHARACTER*10 printed
    // eight NULs then "ab".  ADJUSTL below already padded; this is its
    // mirror and was missing the same loop.
    for (size_t i = 0; i < offset; i++) {
        result(i + 1) = ' ';
    }
    for (size_t i = 0; i < lt; i++) {
        result(offset + i + 1) = s.data()[i];
    }
    return result;
}

// Overload: std::string (substring result) — the mirror of adjstr below, and
// the shape ADJUSTL sees whenever its argument is a substring result.
inline std::string adjustl(const std::string& s) {
    size_t lt = s.find_first_not_of(' ');
    if (lt == std::string::npos) {
        return std::string(s.size(), ' ');
    }
    size_t n = s.size() - lt;
    std::string result(s.size(), ' ');
    result.replace(0, n, s, lt, n);
    return result;
}

// ── ADJUSTL / ADJUSTR — the remaining CHARACTER receivers ──
// The three definitions above cover the OWNING fixed-length receiver
// (fstring<N>) and the std::string one the substring proxy hands over.
// The other runtime CHARACTER representations had none, so the same
// Fortran statement failed for each of them:
//
//     character(len=*),intent(inout) :: s   ;  s = adjustl(s)  -> fstring_view
//     character(len=:),allocatable   :: s   ;  s = adjustl(s)  -> fortran_char
//     character(len=n)               :: s   ;  s = adjustl(s)  -> fstring_dyn
//
// with "no matching function for call to 'adjustl(...)'".  TRIM (line 3086)
// and REPEAT (line 3112) already enumerate the whole set of runtime string
// types; ADJUSTL/ADJUSTR enumerated only the owning one, and that — not
// "ADJUSTL is unsupported" — is the defect.  A fixed-length local is the
// control that compiles either way.
//
// The result is std::string, exactly as REPEAT returns and as the
// std::string overload above does: left-justifying WRITES the trailing
// blanks, so unlike TRIM it cannot be a window into the receiver's buffer,
// and a dynamic-length CHARACTER is therefore the honest representation.
// Each overload takes the receiver's full declared length (ADJUSTL keeps
// LEN) and delegates to the std::string implementation, so the padding
// semantics exist in one body.
//
// ``data()`` is null for an unallocated receiver — a DEALLOCATEd
// ``fortran_char`` keeps its old ``len_`` (see the class note above), and
// generated code hands that same shape to a ``character(len=*)`` dummy as
// ``fstring_view(s.data(), s.len())``.  ``std::string(nullptr, n)`` is a
// length_error/read past the source, so the null case is an empty result
// (LEN() of an unallocated allocatable is 0) instead of a read of ``len``
// bytes through a null pointer.
inline std::string adjustl(const fstring_view& s) {
    return s.data() ? adjustl(std::string(s.data(), s.len())) : std::string();
}
inline std::string adjustl(const fstring_dyn& s) {
    return adjustl(std::string(s.data(), s.size()));
}
inline std::string adjustl(const fortran_char& s) {
    return s.data() ? adjustl(std::string(s.data(), s.size())) : std::string();
}

// Overload: std::string (substring result)
inline std::string adjstr(const std::string& s) {
    size_t lt = s.find_last_not_of(' ');
    if (lt == std::string::npos) {
        return std::string(s.size(), ' ');
    }
    ++lt;  // convert to length
    size_t offset = s.size() - lt;
    std::string result(s.size(), ' ');
    result.replace(offset, lt, s, 0, lt);
    return result;
}

// ADJUSTR — the same three receivers as adjustl above, with the same
// unallocated-receiver guard; the std::string body is shared, so the
// space-padding rule lives in one place.
inline std::string adjstr(const fstring_view& s) {
    return s.data() ? adjstr(std::string(s.data(), s.len())) : std::string();
}
inline std::string adjstr(const fstring_dyn& s) {
    return adjstr(std::string(s.data(), s.size()));
}
inline std::string adjstr(const fortran_char& s) {
    return s.data() ? adjstr(std::string(s.data(), s.size())) : std::string();
}

// ── INDEX(s, substring, back) — find substring position ──
// Returns 0 if not found (Fortran convention)

template<typename R = f2c_i4, size_t N>
R index(const fstring<N>& s, const fstring<N>& sub, bool back = false) {
    std::string haystack(s.data(), N);
    std::string needle(sub.data(), sub.len_trim());

    if (needle.empty()) return 1;  // Fortran: INDEX(s, '') = 1

    size_t pos;
    if (back) {
        pos = haystack.rfind(needle);
    } else {
        pos = haystack.find(needle);
    }

    if (pos == std::string::npos) return 0;
    return static_cast<R>(pos + 1);  // 1-based
}
// Overload: fstring + const char*
template<typename R = f2c_i4, size_t N>
R index(const fstring<N>& s, const char* sub, bool back = false) {
    if (!sub || !*sub) return 1;
    // Single-char needle: scan the fixed buffer directly (memchr) — no
    // std::string haystack/needle heap builds.  Converted per-character
    // string routines (TO_UPPER's INDEX(LOW, s(I:I)) where s(I:I) lowers to
    // a 1-char std::string) call this per character.
    if (sub[1] == '\0') {
        if (back) {
            for (int i = (int)N - 1; i >= 0; --i)
                if (s.data()[i] == sub[0]) return (f2c_i4)i + 1;
        } else {
            const char* p = static_cast<const char*>(
                std::memchr(s.data(), sub[0], N));
            if (p) return (f2c_i4)(p - s.data()) + 1;
        }
        return 0;
    }
    size_t sublen = std::strlen(sub);
    std::string haystack(s.data(), N);
    std::string needle(sub, sublen);

    size_t pos;
    if (back) pos = haystack.rfind(needle);
    else pos = haystack.find(needle);

    if (pos == std::string::npos) return 0;
    return static_cast<R>(pos + 1);
}

// Overload: std::string (substring result) + const char*
template<typename R = f2c_i4>
inline R index(const std::string& s, const char* sub, bool back = false) {
    if (!sub || !*sub) return 1;
    size_t sublen = std::strlen(sub);
    std::string needle(sub, sublen);

    size_t pos;
    if (back) pos = s.rfind(needle);
    else pos = s.find(needle);

    if (pos == std::string::npos) return 0;
    return static_cast<R>(pos + 1);
}

// Overload: std::string + single char
template<typename R = f2c_i4>
inline R index(const std::string& s, char c, bool back = false) {
    size_t pos;
    if (back) pos = s.rfind(c);
    else pos = s.find(c);

    if (pos == std::string::npos) return 0;
    return static_cast<R>(pos + 1);
}

// Overload: fstring<N> + single char.  Non-allocating: scan the fixed
// buffer directly (memchr) instead of heap-building a std::string haystack
// just to call .find(char).  Converted per-char string routines (e.g.
// TO_UPPER's INDEX(LOW, char)) call this per character — the old
// std::string build was a heap alloc per call.
template<typename R = f2c_i4, size_t N>
inline R index(const fstring<N>& s, char c, bool back = false) {
    if (back) {
        for (int i = (int)N - 1; i >= 0; --i)
            if (s.data()[i] == c) return (f2c_i4)i + 1;
    } else {
        const char* p = static_cast<const char*>(
            std::memchr(s.data(), c, N));
        if (p) return (f2c_i4)(p - s.data()) + 1;
    }
    return 0;
}

// Overload: fstring_view + const char*
template<typename R = f2c_i4>
inline R index(const fstring_view& s, const char* sub, bool back = false) {
    if (!sub || !*sub) return 1;
    // Single-char needle (the overwhelmingly common case — per-character
    // INDEX in converted string loops): scan the view's buffer directly,
    // no std::string haystack build.
    if (sub[1] == '\0') {
        const size_t n = s.capacity();
        const char* d = s.data();
        if (back) {
            for (int i = (int)n - 1; i >= 0; --i)
                if (d[i] == sub[0]) return (f2c_i4)i + 1;
        } else {
            const char* p = static_cast<const char*>(std::memchr(d, sub[0], n));
            if (p) return (f2c_i4)(p - d) + 1;
        }
        return 0;
    }
    std::string haystack(s.data(), s.capacity());
    return index(haystack, sub, back);
}

// Overload: fstring_view + single char (e.g. INDEX(s, ACHAR(9)) — ACHAR
// lowers to a bare char, not a string).  Non-allocating memchr scan.
template<typename R = f2c_i4>
inline R index(const fstring_view& s, char c, bool back = false) {
    if (back) {
        for (int i = (int)s.capacity() - 1; i >= 0; --i)
            if (s.data()[i] == c) return (f2c_i4)i + 1;
    } else {
        const char* p = static_cast<const char*>(
            std::memchr(s.data(), c, s.capacity()));
        if (p) return (f2c_i4)(p - s.data()) + 1;
    }
    return 0;
}

// Overload: a SUBSTRING PROXY as the needle (e.g. INDEX(S, A(i:i)) — the
// converted per-character loop TO_UPPER generates).  Without it the proxy
// converts to std::string through its operator, AND the haystack is built as
// one more std::string — two heap allocations per call, inside a loop that
// runs once per output character.  Route both sides through the
// length-delimited const char* overload instead.
template<typename R = f2c_i4, typename S>
inline R index(const fstring_view& s, const substr_proxy<S>& sub, bool back = false) {
    const size_t n = sub.size();
    if (n == 0) return 1;                                  // empty needle → 1
    if (n == 1) return index<R>(s, sub.data()[0], back);    // hot case: no alloc
    return index<R>(s, sub.str().c_str(), back);
}

// Overload: std::string + fixed string (e.g. a CHARACTER(1) arg).  A bare
// ``fstring<N>::data()`` is NOT NUL-terminated, so the const char* overload
// above would strlen() past the buffer and read garbage — INDEX then misses
// the needle and returns 0 (gap_cshift: INDEX('SPC = 1', '=') → 0).  Use the
// fixed string's explicit length instead.
template<typename R = f2c_i4, size_t N>
inline R index(const std::string& s, const fstring<N>& sub, bool back = false) {
    std::string needle(sub.data(), sub.len_trim());
    size_t pos = back ? s.rfind(needle) : s.find(needle);
    if (pos == std::string::npos) return 0;
    return static_cast<R>(pos + 1);
}

// Overload: fstring_view + fixed string
template<typename R = f2c_i4, size_t N>
inline R index(const fstring_view& s, const fstring<N>& sub, bool back = false) {
    std::string haystack(s.data(), s.capacity());
    return index(haystack, sub, back);
}

// Overload: fstring_view + std::string (e.g. from sub.substr(lo, hi))
template<typename R = f2c_i4>
inline R index(const fstring_view& s, const std::string& sub, bool back = false) {
    return index(s, sub.c_str(), back);
}

// Overload: fstring<N> + substring proxy (e.g. INDEX(LOW, IN_TEXT(i:i)) —
// the converted per-character loop TO_UPPER generates, with a fixed literal
// as the haystack).  Same reasoning as the fstring_view overload above; this
// spelling is the one that actually binds for a fixed-length haystack.
template<typename R = f2c_i4, size_t N, typename S>
inline R index(const fstring<N>& s, const substr_proxy<S>& sub, bool back = false) {
    const size_t n = sub.size();
    if (n == 0) return 1;                                   // empty needle → 1
    if (n == 1) return index<R>(s, sub.data()[0], back);     // hot case: no alloc
    return index<R>(s, sub.str().c_str(), back);
}

// Overload: fstring<N> + std::string (substring result, e.g. s(i:j))
template<typename R = f2c_i4, size_t N>
inline R index(const fstring<N>& s, const std::string& sub, bool back = false) {
    return index(s, sub.c_str(), back);
}

// ── Overloads: fstring_dyn (automatic-length CHARACTER, e.g.
// CHARACTER(LEN=LEN(dummy)) :: v, lowered to f2c::fstring_dyn) ──
// Mirrors the fstring_view family: build a length-delimited haystack from
// data()/capacity() (capacity() == the declared runtime length, so trailing
// spaces are searched like any other CHARACTER), then delegate.

// fstring_dyn + const char* (e.g. INDEX(card2, ',') — gap_fstring_dyn_index)
template<typename R = f2c_i4>
inline R index(const fstring_dyn& s, const char* sub, bool back = false) {
    std::string haystack(s.data(), s.capacity());
    return index(haystack, sub, back);
}

// fstring_dyn + single char (e.g. INDEX(s, ACHAR(9)))
template<typename R = f2c_i4>
inline R index(const fstring_dyn& s, char c, bool back = false) {
    std::string haystack(s.data(), s.capacity());
    return index(haystack, c, back);
}

// fstring_dyn + fixed string (CHARACTER(N) needle)
template<typename R = f2c_i4, size_t N>
inline R index(const fstring_dyn& s, const fstring<N>& sub, bool back = false) {
    std::string haystack(s.data(), s.capacity());
    return index(haystack, sub, back);
}

// fstring_dyn + std::string (substring result, e.g. s(i:j))
template<typename R = f2c_i4>
inline R index(const fstring_dyn& s, const std::string& sub, bool back = false) {
    return index(s, sub.c_str(), back);
}

// ── SCAN(s, set, back) — find first/last char in set ──
//
// SCAN's two operands are INDEPENDENT CHARACTER objects: the string is
// whatever the source names (an assumed-length dummy, a fixed-length object,
// a substring, an intrinsic's result) and the SET is whatever CHARACTER
// expression it names.  The historical single overload was templated on ONE
// ``N`` for both, so it could only bind a set of the haystack's own width —
// a converted ``SCAN(dummy, c_punc)`` (a LEN=* dummy and a LEN=5 constant)
// or ``SCAN(c, 'ab')`` matched no overload and failed to compile.  Each
// operand is therefore normalized to a (pointer, length) pair by the small
// adapter below, and the overload set mirrors INDEX's: every operand shape
// the lowering actually emits (each one measured on a corpus).
//
// LENGTH rule, shared by both operands: a CHARACTER object's extent — N for
// ``fstring<N>``, ``capacity()`` for ``fstring_view`` / ``fstring_dyn`` (a
// view's extent IS its length; a dyn's is its current size), ``size()`` for a
// substring or intrinsic result (``std::string``).  A literal's bound includes
// one C++ terminator. All preceding bytes, including NULs, are data.
// As in fstring's constructors, constrain the pointer overload so that
// an array cannot decay to a pointer and lose its bound.
template<size_t N> inline size_t _slen(const char (&)[N]) { return N - 1; }
template<typename P>
inline std::enable_if_t<std::is_same_v<P, const char*> || std::is_same_v<P, char*>, size_t>
_slen(const P& s) { return s ? std::strlen(s) : 0; }
inline size_t _slen(const std::string& s) { return s.size(); }
template<size_t N> inline size_t _slen(const fstring<N>&) { return N; }
inline size_t _slen(const fstring_view& s) { return s.capacity(); }
inline size_t _slen(const fstring_dyn& s) { return s.capacity(); }
// ``fortran_char`` — the deferred-length ALLOCATABLE descriptor's scalar
// form, the one CHARACTER shape the enumeration above did not name.  Teaching
// it to this pair is what the whole intrinsic family reads (``scan`` already
// does; ``index``'s fallback below does too), so a deferred-length receiver
// works for every intrinsic at once instead of one more overload per call.
inline size_t _slen(const fortran_char& s) { return s.capacity(); }

inline const char* _sptr(const std::string& s) { return s.data(); }
template<size_t N> inline const char* _sptr(const fstring<N>& s) { return s.data(); }
inline const char* _sptr(const fstring_view& s) { return s.data(); }
inline const char* _sptr(const fstring_dyn& s) { return s.data(); }
// ``data()``, not the class's ``operator const char*``: the raw pointer is the
// one that goes null when the variable is deallocated, which is the state the
// empty-value rule above answers.
inline const char* _sptr(const fortran_char& s) { return s.data(); }
// A C STRING — a literal or a ``const char*`` — is its own pointer.  This
// overload is what keeps a literal from taking the ``std::string`` one above:
// that one builds a TEMPORARY to bind its reference, and the pointer it
// returns dies with the temporary at the end of the full-expression that
// called it.  Without this overload a literal operand left a dangling
// needle, measured as AddressSanitizer's "stack-use-after-scope" in
// ``_index_n``'s ``memcmp`` and, at -O2 without the sanitizer, as
// ``INDEX('100101','10', mask)`` answering 0 for every element
// (gap_dg_index_3).
inline const char* _sptr(const char* s) { return s; }
// A SUBSTRING is a CHARACTER object of its own width — the proxy iterates the
// owner's storage, but the extent it denotes is its own, so a length read
// through this pair answers the window and not the owner.
template<typename S> inline size_t _slen(const substr_proxy<S>& s) {
    return s.size();
}
template<typename S> inline const char* _sptr(const substr_proxy<S>& s) {
    return s.data();
}
template<typename S> inline size_t _slen(const scalar_ptr<S>& s) {
    return s.ptr_ ? _slen(*s.ptr_) : 0;
}
template<typename S> inline const char* _sptr(const scalar_ptr<S>& s) {
    return s.ptr_ ? _sptr(*s.ptr_) : "";
}
template<typename T> inline size_t _slen(const common_ref<T>& s) {
    return _slen(static_cast<const T&>(s));
}
template<typename T> inline const char* _sptr(const common_ref<T>& s) {
    return _sptr(static_cast<const T&>(s));
}

// Space-padded CHARACTER relational comparisons for unpadded C++ string expressions
// (``"a" + f2c::trim(b)``, string literals, ``char_``, ``repeat``).
template <typename A, typename B>
inline bool str_rel_eq(const A& a, const B& b) {
    return _str_eq(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template <typename A, typename B>
inline bool str_rel_ne(const A& a, const B& b) {
    return _str_ne(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template <typename A, typename B>
inline bool str_rel_lt(const A& a, const B& b) {
    return _str_lt(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template <typename A, typename B>
inline bool str_rel_le(const A& a, const B& b) {
    return _str_le(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template <typename A, typename B>
inline bool str_rel_gt(const A& a, const B& b) {
    return _str_gt(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template <typename A, typename B>
inline bool str_rel_ge(const A& a, const B& b) {
    return _str_ge(_sptr(a), _slen(a), _sptr(b), _slen(b));
}

// ── ALLOCATE(s, SOURCE=/MOLD=) on a CHARACTER descriptor ──────────────
// The member the free ``f2c::resize_like`` forwards to (array_v2.h), for the
// one allocate-object whose SHAPE IS ITS LENGTH.  A deferred-length CHARACTER
// is sized by a statement that states a length — a type-spec, or SOURCE=/MOLD=
// (F2018 C945 makes one of the two mandatory) — and for the alloc-opt form the
// only thing the statement has in hand is the OPERAND, never its length as an
// expression.  ``resize_like`` is exactly that conversion, under the name the
// array containers already answer it to, so an ALLOCATE has ONE spelling for
// "size the object like this operand" whatever the object turns out to be.
//
// The length comes from ``_slen`` — the length adapter the intrinsic family
// below already reads — so a literal, a C string, a ``std::string`` (what
// REPEAT returns), a substring, and a CHARACTER object all answer with their
// own Fortran LEN, and an operand no adapter knows fails to compile rather
// than sizing the object to a guess.
//
// DEFINED OUT OF LINE, here: ``_slen``'s overload set is declared above this
// point but below the class, and a dependent call in a class-body member would
// otherwise reach it only through argument-dependent lookup — which a
// ``const char*`` operand has none of.
template<typename A>
inline int fortran_char::resize_like(const A& a) {
    return resize(_slen(a));
}

// Fortran SCAN compares the set's WHOLE declared extent: every character of
// the set — trailing blanks included — is a member (F2018 16.9.168), so
// ``SCAN('ab cd', ' ')`` answers 3.  This holds only for a set that IS all
// blanks; a fixed-width constant such as ``c_punc = ' ,;-:'`` declares its
// own width, and a set whose value is shorter than that object is padded with
// blanks, which the source did not put there.  The two cannot be told apart
// from the bytes alone, so the LENGTHS are taken at their word (the C string
// and single-char overloads state the source's own extent exactly, and the
// CHARACTER-object overloads state the object's, which is what the Fortran
// scalar has) and the set is not trimmed.  ``SCAN(s, '')`` is the
// ``set_len == 0`` case, answered 0 as Fortran requires.
inline f2c_i4 _scan_n(const char* src, size_t len, const char* set,
                      size_t set_len, bool back) {
    if (set_len == 0) return 0;   // Fortran: SCAN(s, '') = 0
    if (back) {
        for (size_t i = len; i > 0; i--) {
            for (size_t j = 0; j < set_len; j++) {
                if (src[i-1] == set[j]) return static_cast<f2c_i4>(i);
            }
        }
    } else {
        for (size_t i = 0; i < len; i++) {
            for (size_t j = 0; j < set_len; j++) {
                if (src[i] == set[j]) return static_cast<f2c_i4>(i + 1);
            }
        }
    }
    return 0;
}

// Both CHARACTER operands keep their full, independent extents.
//
// ``R`` is the RESULT kind, and it is the DEFAULT INTEGER — F2018 16.9.163 /
// 16.9.187 make SCAN and VERIFY return it, the same rule LEN / INDEX / ICHAR
// state.  The result kind appears nowhere in the arguments, so it cannot be
// deduced and the CALLER names it (``f2c::scan<f2c_i8>(...)`` under -i8).
// Pinning it to ``f2c_i4`` was a wrong-VALUE defect: the slot was filled with
// 4 bytes where the callee's default INTEGER is 8, and the comparison that
// reads it saw the high half as garbage (measured:
// gap_dg_intrinsics_kind_argument_1's ``check(scan(...), 7)`` under -i8).
// The default keeps every hand-written use compiling.
template<typename R = f2c_i4, typename S, typename T>
R scan(const S& s, const T& set, bool back = false) {
    return static_cast<R>(_scan_n(_sptr(s), _slen(s), _sptr(set),
                                  _slen(set), back));
}

// A single char as the set is a length-1 set — the shape ``SCAN(s,
// ACHAR(9))`` lowers to (ACHAR is a bare ``static_cast<char>``).  More
// specialized than the two-operand template above, so it wins for a char set.
template<typename R = f2c_i4, typename S>
R scan(const S& s, char c, bool back = false) {
    return static_cast<R>(_scan_n(_sptr(s), _slen(s), &c, 1, back));
}

// ── INDEX(s, sub, back) — the operand-shape fallback ─────────────
//
// INDEX is a SUBSTRING search (F2018 16.9.118), not a character-set scan:
// every character of the needle must match in sequence.  The overload set
// above names one entry per spelling the lowering emits (literal / char /
// fstring<N> / fstring_view / fstring_dyn / std::string); a shape it does not
// name had NO entry at all — the deferred-length receiver (``fortran_char``)
// reported by the corpus, and likewise ``INDEX(view, view)``.  This fallback
// is written in terms of the ``_sptr`` / ``_slen`` pair, so it accepts
// exactly the operand shapes this header defines as CHARACTER: a shape is
// taught to the whole family by teaching it that pair (see ``scan``), never
// by adding one more overload per intrinsic.
//
// It is LESS specialized than every named overload above, so a spelling with
// its own entry still gets it.  ``substr_proxy`` is EXCLUDED on purpose: a
// section already binds the named ``index(..., const substr_proxy<S>&)``
// overloads (which materialize a ``std::string`` first), and letting this
// fallback take a proxy reads the section's OWNER through a view whose
// lifetime is the full expression — a stack-use-after-scope, measured to
// answer 0 at -O2 where the named overload answers the position.
template<typename S, typename T>
f2c_i4 _index_n(const S& s, const T& sub, bool back, int) {
    const char* n = _sptr(sub);
    const size_t nlen = n ? _slen(sub) : 0;
    if (nlen == 0) return 1;                      // INDEX(s, '') = 1
    const char* h = _sptr(s);
    const size_t hlen = h ? _slen(s) : 0;
    if (nlen > hlen) return 0;
    if (back) {
        for (size_t i = hlen - nlen + 1; i-- > 0; ) {
            if (std::memcmp(h + i, n, nlen) == 0) return static_cast<f2c_i4>(i + 1);
        }
    } else {
        for (size_t i = 0; i + nlen <= hlen; ++i) {
            if (std::memcmp(h + i, n, nlen) == 0) return static_cast<f2c_i4>(i + 1);
        }
    }
    return 0;
}

// The generic INDEX binds only when BOTH operands are CHARACTER AND neither is
// a section (a section keeps its named overloads, above).
template<typename X> struct _is_index_proxy : std::false_type {};
template<typename S> struct _is_index_proxy<substr_proxy<S>> : std::true_type {};

template<typename X, typename = void> struct _is_index_operand : std::false_type {};
template<typename X>
struct _is_index_operand<X, std::void_t<
        decltype(_slen(std::declval<const std::decay_t<X>&>())),
        decltype(_sptr(std::declval<const std::decay_t<X>&>()))>>
    : std::integral_constant<bool, !_is_index_proxy<std::decay_t<X>>::value> {};
template<typename X>
inline constexpr bool _is_index_operand_v = _is_index_operand<X>::value;

template<typename R = f2c_i4, typename S, typename T,
         std::enable_if_t<_is_index_operand_v<S> && _is_index_operand_v<T>, int> = 0>
inline R index(const S& s, const T& sub, bool back = false) {
    return static_cast<R>(_index_n(s, sub, back, 0));
}

// A SECTION as the HAYSTACK — ``INDEX(chrs(14:), expr)`` (F2018 9.4.2 makes
// the section a CHARACTER value like any other).  The generic overload above
// excludes proxies on purpose (a section already binds the named
// ``index(..., const substr_proxy<S>&)`` overloads as its NEEDLE, and reading
// the owner through a view there was a stack-use-after-scope).  Here the
// proxy is the haystack, so it is MATERIALIZED first — one owned
// ``std::string`` of the window — and the search then runs over that copy.
// Without this the reference had no candidate at all (measured:
// gap_dg_substr_5's ``INDEX(chrs(:12), expr)``).
template<typename R = f2c_i4, typename S, typename T>
inline R index(const substr_proxy<S>& s, const T& sub, bool back = false) {
    return index<R>(s.str(), sub, back);
}

// ── Padded comparison over any CHARACTER value ─────────────────
// The ``_sptr``/``_slen`` pair is this header's ONE statement of "this is a
// CHARACTER value", so these four free functions serve every shape the
// runtime has (a literal, an ``fstring``, a view, ``std::string``, a
// substring) and a caller never has to know which it holds.  Lowering emits
// them where std::string's unpadded operators would be wrong.
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_eq(const A& a, const B& b) {
    return _str_eq(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_ne(const A& a, const B& b) {
    return _str_ne(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_lt(const A& a, const B& b) {
    return _str_lt(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_le(const A& a, const B& b) {
    return _str_le(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_gt(const A& a, const B& b) {
    return _str_gt(_sptr(a), _slen(a), _sptr(b), _slen(b));
}
template<typename A, typename B,
         std::enable_if_t<
             std::is_convertible_v<decltype(_sptr(std::declval<const A&>())),
                                   const char*>
             && std::is_convertible_v<decltype(_sptr(std::declval<const B&>())),
                                      const char*>, int> = 0>
inline bool str_ge(const A& a, const B& b) {
    return _str_ge(_sptr(a), _slen(a), _sptr(b), _slen(b));
}

// ── A one-CHARACTER operand (CHAR / ACHAR) ───────────────────
// The one-character family lowers to a bare ``char`` (``static_cast<char>``),
// and Fortran compares it as the CHARACTER of length one it is — so it takes
// the same padded comparison, never C++'s integer ``==`` (which also loses
// the length rule entirely).  The type has no storage to hand over, so each
// spelling is stated here rather than through a second ``_sptr`` overload
// that would have to return a pointer into a temporary.
#define F2C_STR_CMP_CHAR(FN, RAW)                                            \
    template<typename A, typename = decltype(                                \
                 _slen(std::declval<const std::decay_t<A>&>())),             \
             typename = decltype(                                            \
                 _sptr(std::declval<const std::decay_t<A>&>()))>             \
    inline bool FN(const A& a, char b) {                                     \
        return RAW(_sptr(a), _slen(a), &b, 1);                               \
    }                                                                        \
    template<typename B, typename = decltype(                                \
                 _slen(std::declval<const std::decay_t<B>&>())),             \
             typename = decltype(                                            \
                 _sptr(std::declval<const std::decay_t<B>&>()))>             \
    inline bool FN(char a, const B& b) {                                     \
        return RAW(&a, 1, _sptr(b), _slen(b));                               \
    }
F2C_STR_CMP_CHAR(str_eq, _str_eq)
F2C_STR_CMP_CHAR(str_ne, _str_ne)
F2C_STR_CMP_CHAR(str_lt, _str_lt)
F2C_STR_CMP_CHAR(str_le, _str_le)
F2C_STR_CMP_CHAR(str_gt, _str_gt)
F2C_STR_CMP_CHAR(str_ge, _str_ge)
#undef F2C_STR_CMP_CHAR

// ── VERIFY(s, set, back) — find first char NOT in set ──
//
// VERIFY is a CHARACTER intrinsic exactly as SCAN is: both operands are
// CHARACTER(*), and one call site may spell either of them as a literal, a
// CHARACTER object, a substring or an intrinsic result.  The operand shape is
// therefore stated the SAME way the rest of this family states it — the
// (``_sptr``, ``_slen``) pair above — instead of the single
// ``fstring<N>``/``fstring<N>`` form, which demanded that BOTH operands be
// objects of the SAME width and so matched none of the spellings the lowering
// emits: ``verify('ab', '')`` (literal vs literal), ``verify(c1, "1")`` with
// LEN(STRING) != LEN(SET), a substring receiver
// (gfortran.dg/verify_2.f90, intrinsic_verify_1.f90, fmt_fw_d.f90).
//
// Two rules come for free once the pair states the operands, and both were
// measured against gfortran 15 under this harness's flags:
//
//  * SET is compared at ITS OWN extent, never trimmed.  The old body's
//    ``len_trim()`` dropped a blank the source declares, so
//    ``verify('a b', 'ab ')`` (set written with a trailing blank, which IS a
//    member) answered 2 where gfortran answers 0, and ``verify('x y', s2)``
//    with ``character(3) :: s2 = 'ab '`` answered 0 where gfortran answers 1.
//    ``_slen`` states exactly that extent for every shape — N for
//    ``fstring<N>``, so an OBJECT's trailing blanks count; ``strlen`` for a
//    literal, so its own written width counts.
//
//  * An EMPTY set is not one answer for both directions.  With no member
//    character the forward scan stops at the FIRST position (1 whenever
//    LEN(STRING) > 0, 0 when STRING is empty) while the backward scan stops
//    at the LAST (LEN(STRING)).  The old body returned 1 for both, so
//    gfortran.dg/verify_2.f90's ``verify('abc', '', .true.) /= 3`` would have
//    failed had it ever compiled.
//
// The walk is the ``_verify_n`` helper's, and ``verify`` is a ONE-STATEMENT
// forward to it — the same arrangement ``scan``/``_scan_n`` already uses, and
// it is load-bearing rather than stylistic: ``_sptr`` of an operand that has
// no pointer of its own (a literal, a substring, an intrinsic result) answers
// from a temporary that lives until the end of the full-expression CONTAINING
// its call.  Split over four declarations, each pair would be its own
// full-expression and the pointer would dangle before the loop reads it —
// measured as ``verify(c4, "A")`` answering 1 for ``c4 = 'ABBA'`` once another
// call had reused that stack slot, while the identical call in isolation
// answered 2.
inline f2c_i4 _verify_n(const char* src, size_t slen,
                        const char* set, size_t set_len, bool back) {
    if (set_len == 0) {
        // No character is a member: forward reports position 1 (absent for an
        // empty STRING, which has no position 1), backward LEN(STRING).
        if (back) return static_cast<f2c_i4>(slen);
        return slen > 0 ? static_cast<f2c_i4>(1) : static_cast<f2c_i4>(0);
    }
    if (slen == 0) return 0;

    if (back) {
        for (size_t i = slen; i > 0; i--) {
            bool found = false;
            for (size_t j = 0; j < set_len; j++) {
                if (src[i-1] == set[j]) { found = true; break; }
            }
            if (!found) return static_cast<f2c_i4>(i);
        }
    } else {
        for (size_t i = 0; i < slen; i++) {
            bool found = false;
            for (size_t j = 0; j < set_len; j++) {
                if (src[i] == set[j]) { found = true; break; }
            }
            if (!found) return static_cast<f2c_i4>(i + 1);
        }
    }
    return 0;
}

template<typename R = f2c_i4, typename S, typename T>
inline R verify(const S& s, const T& set, bool back = false) {
    return static_cast<R>(_verify_n(_sptr(s), _slen(s),
                                    _sptr(set), _slen(set), back));
}

// ── ICHAR / CHAR ──

template<typename R = f2c_i4, size_t N>
R ichar(const fstring<N>& s) {
    return static_cast<R>(static_cast<unsigned char>(s.data()[0]));
}

// Overload for plain char (CHARACTER*1 in generated code)
template<typename R = f2c_i4>
inline R ichar(char c) {
    return static_cast<R>(static_cast<unsigned char>(c));
}

// Overload: std::string (substring result, e.g. s(i:i), TRIM, ...)
template<typename R = f2c_i4>
inline R ichar(const std::string& s) {
    return static_cast<R>(static_cast<unsigned char>(s[0]));
}

// Overload: fstring_view (CHARACTER*(*) argument)
template<typename R = f2c_i4>
inline R ichar(const fstring_view& s) {
    return static_cast<R>(static_cast<unsigned char>(s.data()[0]));
}

// Overload: fstring_dyn (deferred-length / elem_substr result)
template<typename R = f2c_i4>
inline R ichar(const fstring_dyn& s) {
    return s.len() > 0
        ? static_cast<R>(static_cast<unsigned char>(s.data()[0]))
        : static_cast<R>(0);
}

inline fstring<1> fchar(f2c_i4 i) {
    fstring<1> result;
    result(1) = static_cast<char>(i);
    return result;
}

// Overload returning plain char for CHARACTER*1
inline char char_to_char(f2c_i4 i) {
    return static_cast<char>(i);
}

// ── LGE / LGT / LLE / LLT (ASCII lexical comparison, F2018 16.9.115–118) ──

inline std::string_view _to_ascii_sv(const char* s) {
    return std::string_view(s);
}
template<typename S,
         typename = decltype(std::declval<const S&>().data(),
                             std::declval<const S&>().size())>
inline std::string_view _to_ascii_sv(const S& s) {
    return std::string_view(s.data(), s.size());
}

inline int _ascii_cmp(std::string_view a, std::string_view b) {
    const size_t n1 = a.size();
    const size_t n2 = b.size();
    const size_t n = n1 > n2 ? n1 : n2;
    const char* p1 = a.data();
    const char* p2 = b.data();
    for (size_t i = 0; i < n; ++i) {
        const unsigned char c1 = (i < n1) ? static_cast<unsigned char>(p1[i])
                                          : static_cast<unsigned char>(' ');
        const unsigned char c2 = (i < n2) ? static_cast<unsigned char>(p2[i])
                                          : static_cast<unsigned char>(' ');
        if (c1 != c2) return (c1 < c2) ? -1 : 1;
    }
    return 0;
}

template<typename A, typename B>
inline bool lge(const A& a, const B& b) {
    return _ascii_cmp(_to_ascii_sv(a), _to_ascii_sv(b)) >= 0;
}
template<typename A, typename B>
inline bool lgt(const A& a, const B& b) {
    return _ascii_cmp(_to_ascii_sv(a), _to_ascii_sv(b)) > 0;
}
template<typename A, typename B>
inline bool lle(const A& a, const B& b) {
    return _ascii_cmp(_to_ascii_sv(a), _to_ascii_sv(b)) <= 0;
}
template<typename A, typename B>
inline bool llt(const A& a, const B& b) {
    return _ascii_cmp(_to_ascii_sv(a), _to_ascii_sv(b)) < 0;
}

// ── LNBLNK(s) — last non-blank character position (1-based) ──
// Works with both fstring<N> and raw char*

template<typename R = f2c_i4, size_t N>
R lnblnk(const fstring<N>& s) {
    for (f2c_i4 i = static_cast<R>(N); i >= 1; i--) {
        if (s.data()[i-1] != ' ') return i;
    }
    return 0;
}

// Overload for raw char* with explicit length (common in converted code)
template<typename R = f2c_i4>
inline R lnblnk(const char* s, f2c_i4 len) {
    for (f2c_i4 i = len; i >= 1; i--) {
        if (s[i-1] != ' ') return i;
    }
    return 0;
}

// ── INDEX / SCAN / VERIFY overloads for raw char* ──────────────
// These work with raw C strings + explicit lengths,
// matching the code generator's char[] output.

template<typename R = f2c_i4>
R index_raw(const char* s, f2c_i4 slen,
            const char* sub, f2c_i4 sublen) {
    if (sublen == 0) return 1;
    for (f2c_i4 i = 0; i <= slen - sublen; i++) {
        bool match = true;
        for (f2c_i4 j = 0; j < sublen; j++) {
            if (s[i+j] != sub[j]) { match = false; break; }
        }
        if (match) return i + 1;
    }
    return 0;
}

// ── LEN_TRIM for std::string (Fortran substring results) ───────

// LEN_TRIM returns the DEFAULT integer kind — 8 bytes under -i8 — so the
// result type is a template parameter the generator names
// (`f2c::len_trim<f2c_i8>(s)`), like LEN/NINT/FLOOR/CEILING.
template<typename R = f2c_i4>
inline R len_trim(const std::string& s) {
    size_t i = s.size();
    while (i > 0 && s[i-1] == ' ') i--;
    return static_cast<R>(i);
}

// A bare ``char`` is a one-character CHARACTER value: LEN is 1, and
// LEN_TRIM is 1 unless that character is a blank.  Both are the ELEMENT the
// runtime's CHAR/ACHAR helpers produce, so an elemental expansion whose
// value operand is one asks exactly these (measured:
// gap_dg_elemental_scalar_args_2's ``len(arg2)`` inside an ELEMENTAL
// function).
template<typename R = f2c_i4>
inline R len(char) {
    return static_cast<R>(1);
}
template<typename R = f2c_i4>
inline R len_trim(char c) {
    return static_cast<R>(c == ' ' ? 0 : 1);
}

// ── LEN_TRIM for fstring<N> (free function, matches member) ───
template<typename R = f2c_i4, size_t N>
inline R len_trim(const fstring<N>& s) {
    return static_cast<R>(s.len_trim());
}
template<typename R = f2c_i4>
inline R len_trim(const fstring_dyn& s) {
    return static_cast<R>(s.len_trim());
}
template<typename R = f2c_i4>
inline R len_trim(const fortran_char& s) {
    return static_cast<R>(s.len_trim());
}

// ── LEN_TRIM for the two shapes a CHARACTER declaration lowers to that
// the set above did not cover ──
//
//  * ``CHARACTER*(*)`` (an assumed-length dummy, e.g. LAPACK's XERBLA
//    SRNAME) lowers to ``fstring_view``;
//  * a CHARACTER member of a COMMON block lowers to
//    ``common_ref<fstring<N>>``.
//
// Both reach ``LEN_TRIM`` in generated code, and neither converted to any
// overload above — 518 of LAPACK's translation units failed with
// "no matching function for call to len_trim<f2c_i4>(...)".  MYSTRAN and
// NASTRAN-95 never instantiated them, so the gap was invisible until a
// corpus used those declaration shapes.
template<typename R = f2c_i4>
inline R len_trim(const fstring_view& s) {
    return static_cast<R>(s.len_trim());
}
// common_ref<T> unwraps to T& through its conversion operator; deduction
// cannot see through it, so the forwarder names T and re-dispatches (the
// same shape as the bit intrinsics' common_ref overloads).
template<typename R = f2c_i4, typename T>
inline R len_trim(const common_ref<T>& s) {
    return len_trim<R>(static_cast<const T&>(s));
}

// ── ALLOCATED() — Fortran ALLOCATED intrinsic for a deferred-length
// ALLOCATABLE CHARACTER descriptor ──
// A descriptor is allocated exactly when its data pointer is non-null — the
// state native ALLOCATE writes and DEALLOCATE resets (the same rule as
// f2c::allocated(fortran_array), fortran_descriptor.h).
inline f2c_l4 allocated(const fortran_char& s) {
    return f2c_l4(s.data() != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}

// ── MOVE_ALLOC between two CHARACTER COMPONENT adapters ──
// The generic ``move_alloc`` takes its operands BY REFERENCE; a by-value
// adapter is an rvalue and cannot bind that, so the adapter pair states the
// transfer explicitly — F2018 16.9.137: TO takes FROM's allocation, FROM
// becomes unallocated.  Through the inherited CHARACTER operations this is
// the same sequence the generic form performs for a scalar descriptor.
template<typename D>
inline void move_alloc(char_component_ref from, D& to) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to = from;
    from.deallocate();
}

template<typename F>
inline void move_alloc(F& from, char_component_ref to) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to = from;
    from.deallocate();
}

inline void move_alloc(char_component_ref from, char_component_ref to) {
    if (!allocated(from)) {
        to.deallocate();
        return;
    }
    to = from;
    from.deallocate();
}

// ── LEN() — Fortran LEN intrinsic ──
// Returns the declared/actual length of a character variable.
// For fstring<N>: compile-time constant N.
// For fstring_dyn: runtime length set by ALLOCATE.
// For fstring_view: runtime length from hidden parameter.
// Fallback for const char*: strlen (for compatibility).
template<typename R = f2c_i4>
inline R len(const fstring_view& s) {
    return static_cast<R>(s.capacity());
}
// LEN of a CHARACTER array of runtime element length (``fstrs_view``) is the
// ELEMENT length — the hidden string-length argument it carries, which is
// what the runtime's ``len`` asks of an ARRAY (``len(const arr<fstring<N>>&)``
// returns the element's N).  Spelled explicitly because the view's own
// ``capacity()`` IS that element length: without this overload LEN would
// still be right by accident, and the intent would be recorded nowhere.
template<typename R = f2c_i4>
inline R len(const fstrs_view& s) {
    return static_cast<R>(s.capacity());
}
// LEN of a SECTION of that view (``len(x(1:))`` over an assumed-length
// CHARACTER array): the same answer, because a section's elements all have
// the parent's element length, which is what ``_elem`` IS.  The section is a
// separate type carrying no ``data``/``capacity``, so the container overload
// below cannot see it and the call had no candidate (measured:
// gap_dg_associate_70's ``associate (t => x(1:)); len(t)``).
template<typename R = f2c_i4>
inline R len(const fstrs_view::section& s) {
    return static_cast<R>(s.elem_len());
}
// SIZE of that same view is its SHAPE — one extent per dimension, which the
// dummy's own declaration (or the descriptor it was bound over) stated.  It
// needs its own overload because the shape-based ``size`` in
// array_intrinsics_v2.h answers DIM-less SIZE from ``capacity()``, which for
// this type is the element LENGTH: that is right for every container whose
// capacity IS its element count (arr, farrs_view, ...) and wrong exactly
// here, where the two are different numbers.  Measured before this overload
// existed: ``SIZE(s)`` printed 5 for a ``CHARACTER(5) :: v(3)`` dummy where
// gfortran prints 3.
template<typename R = f2c_i4>
inline R size(const fstrs_view& s, int dim = 0) {
    return dim > 0 ? static_cast<R>(s.extent(dim - 1))
                   : static_cast<R>(s.count());
}
// SIZE of that view's SECTION (``size(x(1:))`` over an assumed-length
// CHARACTER array).  A section is an ARRAY — its extent is its own element
// COUNT (F2018 16.9.189: SIZE is the extent), and its ``elem_len`` is the
// element LENGTH, which is the quantity ``capacity()`` means for a CHARACTER
// container.  Neither of the two shape-based ``size`` overloads in
// array_intrinsics_v2.h can serve it: the array form is constrained on
// ``array_operand`` (which the section does not satisfy — it carries no
// ``_f2c_rank``/``data()``/``capacity()``), so the call fell to the SCALAR
// fallback, which answers 1.  Measured: the implied-DO the lowering builds
// for ``b(:)(i:i) = char(ichar(a(:)(i:i)) + 4)`` took its upper bound from
// ``size(a(:))``, walked ONE element, and every later element of the write
// read past the generator's materialized buffer —
// gap_dg_deferred_character_8's second element came back as garbage.
template<typename R = f2c_i4>
inline R size(const fstrs_view::section& s, int dim = 0) {
    return dim <= 1 ? static_cast<R>(s.size()) : R(0);
}
template<typename R = f2c_i4>
inline R len(const fstring_dyn& s) {
    return static_cast<R>(s.capacity());
}
template<typename R = f2c_i4>
inline R len(const fortran_char& s) {
    return static_cast<R>(s.capacity());
}
// LEN returns the DEFAULT integer kind: under -i8 the result is 8 bytes,
// and a `void*` ABI callee reads exactly that many.  Returning f2c_i4 there
// left the high half of the callee's MWLEN as stack garbage, which became a
// huge CHARACTER element length and overran the dummy's memset
// (gap_module_char_array_len_arg SIGSEGV).
template<typename R = f2c_i4, size_t N>
inline R len(const fstring<N>&) {
    return static_cast<R>(N);
}
// Fortran LEN(CHAR_ARRAY) — declared element length of a character array
// (CHARACTER(LEN=n) :: A(m) → LEN(A) = n).  The generated CHARACTER
// array is f2c::arr<f2c::fstring<N>> (gap: BD_PARAM0/BD_PCOMP10
// 'no matching function for call to len(...)').
template<typename R = f2c_i4, size_t N, int ND>
inline R len(const arr<fstring<N>, ND>&) {
    return static_cast<R>(N);
}
// ASSOCIATED of a deferred-length CHARACTER POINTER.
//
// ``character(len=:), pointer :: p`` is represented by this view, and its
// association state is exactly the address the view holds: ``p => NULL()``
// sets it to nullptr (see the null-assignment operators above) and
// ``p => target`` binds the target's address and length.  F2018 16.9.160
// asks only whether the pointer is associated with a target, so the answer is
// that address — the same rule ``associated(const scalar_ptr<T>&)`` states
// for the typed descriptors; this overload states it here because this view,
// not ``scalar_ptr``, is what a deferred-length CHARACTER pointer IS.
//
// Without it the intrinsic has no candidate at all for a ``fstring_view``
// operand (measured: gap_dg_optional_deferred_char_1's ``associated(err_msg2)``
// after an assumed-length CHARACTER dummy came back), even though this class's
// declaration comment says the overload exists.
inline f2c_l4 associated(const fstring_view& p) {
    return f2c_l4(p.data() != nullptr ? F2C_LOGICAL_TRUE_4 : 0);
}
// The TARGET form (F2018 16.9.160 p2): true when the pointer designates that
// target — the two denote the same address.
inline f2c_l4 associated(const fstring_view& p, const fstring_view& t) {
    return f2c_l4(p.data() != nullptr && p.data() == t.data()
                  ? F2C_LOGICAL_TRUE_4 : 0);
}
// LEN of a CHARACTER POINTER/ALLOCATABLE descriptor: the length parameter is
// the OBJECT's DECLARATION (F2018 16.9.116 — LEN of a pointer is the length
// of its declared type, not of the target), which the descriptor's own
// ``len()`` member states; a disassociated pointer still answers it.  Same
// rule as ``f2c::len(const scalar_ptr<T>&)`` in f2c_scalar_ptr.h would state,
// placed here beside the other LEN overloads of the CHARACTER family.
// ``scalar_ptr<T>::len()`` is itself a template that exists ONLY for a
// pointee that has a length (``f2c_scalar_ptr.h`` states that).  This free
// overload must therefore carry the SAME constraint, or naming it at all
// instantiates ``p.len()`` for a numeric pointee and the whole candidate set
// fails to compile: ``scalar_ptr<int>::len()`` does not exist, and the error
// surfaced as "no matching function for call to
// ‘f2c::scalar_ptr<int>::len() const’" rather than as "LEN of a non-character
// is not a thing" (measured: gap_dg_optional_absent_10, whose generic
// ``character, pointer :: pp`` pair reaches LEN through the intrinsic's
// overload set).
template<typename R = f2c_i4, typename T,
         typename = decltype(std::declval<const T&>().len())>
inline R len(const scalar_ptr<T>& p) {
    return static_cast<R>(p.len());
}
// The same rule for an array whose ELEMENT width is a runtime value
// (``CHARACTER(LEN=expr) :: v(:)`` — ``fstring_dyn`` elements): LEN(v) is the
// declared element length, and every element of a Fortran CHARACTER array
// shares it, so the first element answers for the type.  Mirror of
// ``fortran_descriptor.h``'s overload for the descriptor spelling of the same
// array (audit 3.14/3.14a: one rule, both containers), and of the fixed-width
// overload above.
template<typename R = f2c_i4, int ND>
inline R len(const arr<fstring_dyn, ND>& a) {
    return a.size() > 0 ? static_cast<R>(a.flat_elem(0).capacity()) : R(0);
}
template<typename R = f2c_i4, int ND>
inline R len(const arr<std::string, ND>& a) {
    return a.size() > 0 ? static_cast<R>(a.flat_elem(0).size()) : R(0);
}
// The same rule for ANY other container of Fortran strings — a POINTER or
// ALLOCATABLE array of CHARACTER is a ``ptr_array``/descriptor, not an
// ``arr``, and LEN of it is still the declared ELEMENT length (F2018
// 16.9.60: "if ARRAY is an array, the value is that of the element type
// parameter").  Keyed on the ELEMENT being a string, so a numeric array
// still has no LEN.
template<typename R = f2c_i4, typename A,
         typename = decltype(std::declval<const A&>().data(),
                             std::declval<const A&>().capacity()),
         typename = std::enable_if_t<is_fstring_like_v<std::remove_cv_t<
             std::remove_reference_t<decltype(
                 std::declval<const A&>().data()[0])>>>>>
inline R len(const A& a) {
    // An object that RECORDS its element width answers from that record
    // first.  It is the only correct source when the element type states no
    // width of its own — the runtime-length marker (``fstring<0>``) is one
    // byte by ``sizeof`` and its elements are packed at the width the
    // ASSOCIATION carries (F2018 7.4.4.2), which no element type can say.
    if constexpr (has_elem_len<A>::value) {
        return static_cast<R>(a.elem_len());
    } else {
        return a.capacity() > 0
            ? static_cast<R>(char_array_elem_len(a.data()[0])) : R(0);
    }
}
// Bare C-array view of a module explicit-shape CHARACTER array — the
// cross-file linker symbol is emitted as ``f2c::fstring<N> ...[M]`` (no
// f2c::arr wrapper, to stay byte-identical with the native-Fortran
// object).  LEN() over that view returns the same declared element
// length (gap_module_char_array_len_arg).
template<typename R = f2c_i4, size_t N, size_t M>
inline R len(const fstring<N> (&)[M]) {
    return static_cast<R>(N);
}
// The same module array, declared as an inline-storage ``f2c::farrs`` (that
// spelling replaced the bare C array for the compile-time shapes this
// overload's predecessor covered).  LEN() is the ELEMENT length — a
// compile-time template argument of the element type, so it is readable off
// the type without touching the object.
template<typename R = f2c_i4, size_t N, int... Spec>
inline R len(const farrs<fstring<N>, Spec...>&) {
    return static_cast<R>(N);
}
template<typename R = f2c_i4, size_t N, int... Spec>
inline R len(const farrs_view<fstring<N>, Spec...>&) {
    return static_cast<R>(N);
}
// LEN of a std::string — the shape the other intrinsics here already take
// (LEN_TRIM, ICHAR, ADJSTR all have a std::string overload; LEN did not),
// and the shape Fortran produces whenever LEN's argument is a substring
// result, e.g. the generated `f2c::len<f2c_i4>(f2c::trim(ccom))`.
template<typename R = f2c_i4>
inline R len(const std::string& s) {
    return static_cast<R>(s.size());
}
template<typename R = f2c_i4>
inline R len(const char* s) {
    return static_cast<R>(std::strlen(s));
}

// ── A whole-array CHARACTER substring write ─────────────────────────
// ``r(:)(i:i) = c`` — a SECTION of a CHARACTER array whose elements are
// substring-designated.  The section is every element, so the statement writes
// the SAME character range of each one; the range is resolved per element
// (``len()`` is a property of the element, whose width may be a runtime value)
// and the value is assigned through the element's own substring write, so
// padding/truncation is the runtime's one rule.  Declared here, beside the
// substring writers it delegates to; defined after ``arr`` (array_v2.h) is
// complete, at the end of this header's out-of-line section.
template <typename Arr, typename Val,
          std::enable_if_t<!std::is_arithmetic_v<std::decay_t<Val>>,
                           int> = 0>
void write_substr_all(const Arr& a, int lo, int hi, const Val& value);

// The same over a variable whose element width is a RUNTIME value
// (``fstring_dyn``): that string's substring writer takes a length, so a
// single character is written as a one-character run of it — the same
// padding/truncation rule, expressed in the argument its API states.
template <typename Arr>
void write_substr_all(const Arr& a, int lo, int hi, char value);

// ── Out-of-line fstring<N>::operator=(const fstring_view&) ─────
// (must be defined after fstring_view is fully declared)

template<size_t N>
inline fstring<N>& fstring<N>::operator=(const fstring_view& other) {
    std::memset(data_, ' ', N);
    size_t copy = other.len() < N ? other.len() : N;
    if (copy > 0) std::memcpy(data_, other.data(), copy);
    return *this;
}

// Out-of-line fstring<N>::write_substr(lo, hi, const fstring_view&) — substring
// assignment from a CHARACTER*(*) parameter, symmetric with operator= above.

template<size_t N>
inline void fstring<N>::write_substr(size_t lo, size_t hi, const fstring_view& other) {
    write_substr(lo, hi, other.data(), other.len());
}

// ── GETENV — Fortran getenv intrinsic ────────────────────────────
// Gets an environment variable value into a Fortran CHARACTER buffer.
// Trailing blanks in NAME are ignored; VALUE is left-justified and blank-padded.
inline void getenv(const char* name, fstring_view value) {
    const size_t cap = value.capacity();
    if (cap == 0 || value.data() == nullptr) return;
    std::memset(value.data(), ' ', cap);
    if (!name) return;
    size_t nlen = std::strlen(name);
    while (nlen > 0 && name[nlen - 1] == ' ') --nlen;
    std::string key(name, nlen);
    const char* env_val = std::getenv(key.c_str());
    if (env_val) {
        size_t len = std::strlen(env_val);
        size_t copy = len < cap ? len : cap;
        std::memcpy(value.data(), env_val, copy);
    }
}

template<size_t N>
inline void getenv(const char* name, f2c::fstring<N>& value) {
    getenv(name, fstring_view(value.data(), N));
}

template<size_t NN>
inline void getenv(const f2c::fstring<NN>& name, fstring_view value) {
    std::string key(name.data(), NN);
    getenv(key.c_str(), value);
}

template<size_t NN, size_t N>
inline void getenv(const f2c::fstring<NN>& name, f2c::fstring<N>& value) {
    getenv(name, fstring_view(value.data(), N));
}

inline void getenv(const fstring_view& name, fstring_view value) {
    std::string key(name.data(), name.len());
    getenv(key.c_str(), value);
}

template<size_t N>
inline void getenv(const fstring_view& name, f2c::fstring<N>& value) {
    getenv(name, fstring_view(value.data(), N));
}

// ── GET_ENVIRONMENT_VARIABLE — Fortran 2003 intrinsic ───────────
// Fills VALUE with the named environment variable's value, left-justified
// and space-padded to VALUE's declared CHARACTER length; LENGTH receives the
// value's full length (0 when the variable is not set); STATUS receives 0 on
// success, -1 when the value is truncated to fit VALUE, or 1 when the
// variable is not set.  Trailing blanks in NAME are ignored (TRIM_NAME
// defaults to .TRUE.).  Semantics verified against gfortran 13.
template<size_t N, typename L, typename S>
inline void get_environment_variable(const char* name,
                                     f2c::fstring<N>& value,
                                     L& length,
                                     S& status) {
    // Ignore trailing blanks in NAME (TRIM_NAME default .TRUE.).
    size_t nlen = std::strlen(name);
    while (nlen > 0 && name[nlen - 1] == ' ') --nlen;
    std::string key(name, nlen);
    const char* env_val = std::getenv(key.c_str());
    std::memset(value.data(), ' ', N);
    if (env_val) {
        const size_t l = std::strlen(env_val);
        length = static_cast<f2c_i4>(l);
        const size_t copy = l < N ? l : N;
        std::memcpy(value.data(), env_val, copy);
        status = (copy < l) ? -1 : 0;
    } else {
        length = 0;
        status = 1;
    }
}

// CHARACTER-variable NAME: pass the fixed buffer length so a space-padded
// (non-null-terminated) fstring is not over-read by strlen.
template<size_t NN, size_t N>
inline void get_environment_variable(const f2c::fstring<NN>& name,
                                     f2c::fstring<N>& value,
                                     f2c_i4& length,
                                     f2c_i4& status) {
    std::string n(name.data(), NN);
    get_environment_variable(n.c_str(), value, length, status);
}

// 3-argument forms (NAME, VALUE, LENGTH) — no STATUS argument.
template<size_t N, typename L>
inline void get_environment_variable(const char* name,
                                     f2c::fstring<N>& value,
                                     L& length) {
    f2c_i4 status = 0;
    get_environment_variable(name, value, length, status);
}

template<size_t NN, size_t N>
inline void get_environment_variable(const f2c::fstring<NN>& name,
                                     f2c::fstring<N>& value,
                                     f2c_i4& length) {
    f2c_i4 status = 0;
    get_environment_variable(name, value, length, status);
}

// ── GETARG — Fortran getarg intrinsic ──────────────────────────
// Copies the i-th command-line argument into buf, space-padded.
// i is 0-based (0 = program name, 1 = first arg, etc.)
inline void getarg(f2c_i4 idx, fstring_view buf) {
    ensure_command_args();
    if (idx >= 0 && idx < _f2c_argc && _f2c_argv != nullptr) {
        const char* arg = _f2c_argv[idx];
        size_t len = std::strlen(arg);
        size_t copy = len < buf.capacity() ? len : buf.capacity();
        std::memcpy(buf.data(), arg, copy);
        for (size_t j = copy; j < buf.capacity(); j++) {
            buf.data()[j] = ' ';
        }
    } else {
        for (size_t j = 0; j < buf.capacity(); j++) {
            buf.data()[j] = ' ';
        }
    }
}

// Template overload for fstring<N>& (compile-time known length)
template<size_t N>
inline void getarg(f2c_i4 idx, fstring<N>& buf) {
    getarg(idx, fstring_view(buf.data(), buf.capacity()));
}

// ── GET_COMMAND_ARGUMENT — Fortran 2003 command-line intrinsic ──
// F2018 16.9.73; semantics verified against gfortran 13
// (libgfortran/intrinsics/args.c).  NUMBER is 0-based (0 = program name).
// VALUE is blank-padded with the argument string; LENGTH receives the
// argument's string length (0 when the argument does not exist); STATUS is
// 0 on success, -1 when VALUE is too short, or 42 (gfortran's
// processor-defined failure code) when NUMBER is out of range.
template<typename I, typename L, typename S>
inline void get_command_argument(I number,
                                 fstring_view value,
                                 L& length,
                                 S& status) {
    ensure_command_args();
    f2c_i4 stat = 0;
    size_t arglen = 0;
    const bool valid = number >= 0 && static_cast<int>(number) < _f2c_argc && _f2c_argv != nullptr;
    if (valid) {
        arglen = std::strlen(_f2c_argv[static_cast<int>(number)]);
    } else {
        stat = 42;
    }
    if (value.capacity() < 1) {
        stat = 42;
    } else {
        std::memset(value.data(), ' ', value.capacity());
    }
    if (valid && value.capacity() >= 1) {
        const size_t copy = arglen < value.capacity() ? arglen : value.capacity();
        std::memcpy(value.data(), _f2c_argv[static_cast<int>(number)], copy);
        if (arglen > value.capacity()) {
            stat = -1;
        }
    }
    length = static_cast<L>(arglen);
    status = static_cast<S>(stat);
}

// fstring<N>& overloads (one per present optional argument, mirroring
// get_environment_variable): the generated call passes fstring variables
// directly, so the fixed length N is known at compile time.
template<size_t N, typename I, typename L, typename S>
inline void get_command_argument(I number,
                                 fstring<N>& value,
                                 L& length,
                                 S& status) {
    get_command_argument(number, fstring_view(value.data(), value.capacity()),
                         length, status);
}

template<size_t N, typename I, typename L>
inline void get_command_argument(I number,
                                 fstring<N>& value,
                                 L& length) {
    f2c_i4 status = 0;
    get_command_argument(number, value, length, status);
}

template<size_t N, typename I>
inline void get_command_argument(I number, fstring<N>& value) {
    f2c_i4 length = 0;
    f2c_i4 status = 0;
    get_command_argument(number, value, length, status);
}

// ── Optional-slot helpers for F2003/F2018 intrinsic subroutines ──
// Keyword calls (e.g. date_and_time(date=d, time=t),
// get_command_argument(i, length=l, status=s)) and deferred-length
// allocatable CHARACTER actuals (fortran_char) route through char_out_slot
// so absent arguments are explicitly represented without positional ambiguity.
struct char_out_slot {
    char* data;
    size_t len;
    bool present;
};

inline char_out_slot absent_char_out() {
    return {nullptr, 0, false};
}

template<size_t N>
inline char_out_slot make_char_out_slot(fstring<N>& s) {
    return {s.data(), N, true};
}

inline char_out_slot make_char_out_slot(fstring_view s) {
    return {s.data(), s.capacity(), true};
}

inline char_out_slot make_char_out_slot(fortran_char& s) {
    return {s.data(), s.len(), true};
}

inline char_out_slot make_char_out_slot(fstring_dyn& s) {
    return {s.data(), s.len(), true};
}

template<typename S>
inline char_out_slot make_char_out_slot(substr_proxy<S> p) {
    return {p.data(), p.size(), true};
}

template<typename T>
inline char_out_slot make_char_out_slot(common_ref<T> s) {
    return make_char_out_slot(static_cast<T&>(s));
}

inline std::string _char_in_str(const char* s) {
    return std::string(s ? s : "");
}

template<size_t N>
inline std::string _char_in_str(const fstring<N>& s) {
    return std::string(s.data(), N);
}

inline std::string _char_in_str(const fstring_view& s) {
    return std::string(s.data() ? s.data() : "", s.len());
}

inline std::string _char_in_str(const fortran_char& s) {
    return std::string(s.data() ? s.data() : "", s.len());
}

inline std::string _char_in_str(const fstring_dyn& s) {
    return std::string(s.data() ? s.data() : "", s.len());
}

inline std::string _char_in_str(const std::string& s) {
    return s;
}

template<typename I, typename L = f2c_i4, typename S = f2c_i4>
inline void get_command_argument(I number, char_out_slot value,
                                 L* length, S* status,
                                 char_out_slot errmsg = absent_char_out()) {
    ensure_command_args();
    f2c_i4 stat = 0;
    size_t arglen = 0;
    const bool valid = number >= 0 && static_cast<int>(number) < _f2c_argc && _f2c_argv != nullptr;
    if (valid) {
        arglen = std::strlen(_f2c_argv[static_cast<int>(number)]);
    } else {
        stat = 42;
    }
    if (value.present) {
        if (value.data && value.len > 0) {
            std::memset(value.data, ' ', value.len);
        }
        if (valid) {
            const size_t cap = value.data ? value.len : 0;
            const size_t copy = arglen < cap ? arglen : cap;
            if (copy > 0) {
                std::memcpy(value.data, _f2c_argv[static_cast<int>(number)], copy);
            }
            if (arglen > cap) {
                stat = -1;
            }
        }
    }
    if (length != nullptr) *length = static_cast<L>(arglen);
    if (status != nullptr) *status = static_cast<S>(stat);
    if (errmsg.present && errmsg.data && errmsg.len > 0 && stat != 0) {
        f2c::fstring_view(errmsg.data, errmsg.len) =
            (stat == -1) ? "Argument truncated" : "Invalid command argument";
    }
}

template<typename N, typename L = f2c_i4, typename S = f2c_i4, typename TN = f2c_l4>
inline void get_environment_variable(const N& name, char_out_slot value,
                                     L* length, S* status,
                                     const TN* trim_name = nullptr,
                                     char_out_slot errmsg = absent_char_out()) {
    std::string key = _char_in_str(name);
    if (trim_name == nullptr || static_cast<bool>(*trim_name)) {
        while (!key.empty() && key.back() == ' ') key.pop_back();
    }
    const char* env_val = std::getenv(key.c_str());
    if (env_val != nullptr) {
        const size_t l = std::strlen(env_val);
        f2c_i4 stat = 0;
        if (value.present) {
            if (value.data && value.len > 0) {
                std::memset(value.data, ' ', value.len);
            }
            const size_t cap = value.data ? value.len : 0;
            const size_t copy = l < cap ? l : cap;
            if (copy > 0) std::memcpy(value.data, env_val, copy);
            if (l > cap) stat = -1;
        }
        if (length != nullptr) *length = static_cast<L>(l);
        if (status != nullptr) *status = static_cast<S>(stat);
    } else {
        if (value.present && value.data && value.len > 0) {
            std::memset(value.data, ' ', value.len);
        }
        if (length != nullptr) *length = static_cast<L>(0);
        if (status != nullptr) *status = static_cast<S>(1);
        if (errmsg.present && errmsg.data && errmsg.len > 0) {
            f2c::fstring_view(errmsg.data, errmsg.len) = "Environment variable not set";
        }
    }
}

// ── SYSTEM — Fortran SYSTEM intrinsic ────────────────────────────
// Executes a shell command and returns the exit status.
// Flushes open Fortran/stdio streams before spawning the subshell, trims
// trailing Fortran blanks, and extracts WEXITSTATUS under ifort ABI.
namespace detail {
inline f2c_i4 exec_system_cmd(const char* ptr, size_t len) {
    while (len > 0 && ptr != nullptr && ptr[len - 1] == ' ') {
        --len;
    }
    std::string cmd_str(ptr != nullptr ? ptr : "", len);
    units().flush_all_unf_bufs();
    std::fflush(nullptr);
    const int rc = std::system(cmd_str.c_str());
#if defined(F2C_COMPILER_IFORT) && (defined(__unix__) || defined(__APPLE__))
    if (rc != -1 && WIFEXITED(rc)) {
        return static_cast<f2c_i4>(WEXITSTATUS(rc));
    }
#endif
    return static_cast<f2c_i4>(rc);
}
} // namespace detail

template<typename Cmd, typename = decltype(_sptr(std::declval<const Cmd&>()))>
inline f2c_i4 system(const Cmd& cmd) {
    return detail::exec_system_cmd(_sptr(cmd), _slen(cmd));
}

template<typename Cmd, typename StatusT,
         typename = decltype(_sptr(std::declval<const Cmd&>()))>
inline void system(const Cmd& cmd, StatusT& status) {
    status = static_cast<StatusT>(detail::exec_system_cmd(_sptr(cmd), _slen(cmd)));
}

// ── EXECUTE_COMMAND_LINE — Fortran 2008 intrinsic subroutine ─────
// F2018 16.9.73: CALL EXECUTE_COMMAND_LINE(COMMAND [, WAIT, EXITSTAT, CMDSTAT, CMDMSG]).
// Always decodes WEXITSTATUS/WTERMSIG on POSIX (both gfortran and ifort report
// the command exit code in EXITSTAT, unlike legacy SYSTEM which differs by ABI).
template<typename Cmd, typename W = f2c_l4, typename E = f2c_i4, typename C = f2c_i4>
inline void execute_command_line(const Cmd& command,
                                 const W* wait = nullptr,
                                 E* exitstat = nullptr,
                                 C* cmdstat = nullptr,
                                 char_out_slot cmdmsg = absent_char_out()) {
    std::string cmd_str = _char_in_str(command);
    while (!cmd_str.empty() && cmd_str.back() == ' ') {
        cmd_str.pop_back();
    }
    units().flush_all_unf_bufs();
    std::fflush(nullptr);
    const bool sync = (wait == nullptr) || static_cast<bool>(*wait);
    f2c_i4 cstat = 0;
    const char* errmsg = nullptr;
    if (!sync) {
        // Per F2018 16.9.73, CMDSTAT = -2 reports that asynchronous execution
        // is not supported; execute synchronously as fallback.
        cstat = -2;
        errmsg = "Asynchronous execution not supported";
    }
    const int rc = std::system(cmd_str.c_str());
    if (rc == -1) {
        cstat = 3;
        errmsg = "Command execution failed";
    } else if (exitstat != nullptr) {
#if defined(__unix__) || defined(__APPLE__)
        if (WIFEXITED(rc)) {
            *exitstat = static_cast<E>(WEXITSTATUS(rc));
        } else if (WIFSIGNALED(rc)) {
            *exitstat = static_cast<E>(128 + WTERMSIG(rc));
        } else {
            *exitstat = static_cast<E>(rc);
        }
#else
        *exitstat = static_cast<E>(rc);
#endif
    }
    if (cmdstat != nullptr) {
        *cmdstat = static_cast<C>(cstat);
    }
    if (cmdmsg.present && cmdmsg.data && cmdmsg.len > 0 && errmsg != nullptr) {
        f2c::fstring_view(cmdmsg.data, cmdmsg.len) = errmsg;
    }
}

// ── Free concatenation operators ────────────────────────────────
// fstring<N> // fstring_view (fixed-length CHARACTER*n concatenated with an
// assumed-length CHARACTER*(*) dummy).  Uses M directly — never the implicit
// const char* conversion of fstring<N> (strlen over non-null-terminated
// storage is undefined behavior; same rationale as the fstring<N> <cmp>
// fstring_view free operators below).
template<size_t N>
inline std::string operator+(const fstring<N>& fs, const fstring_view& v) {
    std::string result(fs.data(), N);
    result.append(v.data(), v.len());
    return result;
}

// fstring<N> // fortran_char and fortran_char // fstring<N> — a fixed-length
// CHARACTER*n concatenated with the deferred-length CHARACTER ALLOCATABLE
// ABI descriptor (the 016-json-fortran ``s = s_indent//true_str``, where
// ``s_indent`` is ``character(kind=CK,len=:),allocatable`` and ``true_str``
// a ``character(len=*),parameter``).
//
// Without these the pair has NO exact match, and fstring<N>'s own
// ``const char*`` friends win by binding ``fortran_char`` through its
// implicit ``operator const char*()``: their body is ``std::string(a)``,
// i.e. a strlen over the descriptor's buffer, which is sized to the DATA and
// is NOT NUL-terminated.  The operand's declared LEN is then replaced by
// whatever bytes follow it in memory — an empty (LEN 0) operand contributed
// four garbage bytes and jf_test_26 printed
// ``  "inputs.l": <4 bytes>true,`` instead of ``  "inputs.l": true,``.
//
// The declared LEN is the authority here as everywhere else in this file:
// each operand contributes its own LEN, never a strlen through
// operator const char*().
template<size_t N>
inline std::string operator+(const fstring<N>& fs, const fortran_char& a) {
    std::string result(fs.data(), N);
    result.append(a.data() ? a.data() : "", a.size());
    return result;
}

template<size_t N>
inline std::string operator+(const fortran_char& a, const fstring<N>& fs) {
    std::string result(a.data() ? a.data() : "", a.size());
    result.append(fs.data(), N);
    return result;
}

// fstring_view // fstring_dyn and fstring_dyn // fstring_view — an
// assumed-length CHARACTER*(*) dummy concatenated with a DEFERRED-length
// CHARACTER value (a runtime-length function result, which the lowering
// materializes as ``f2c::retbuf`` -> ``fstring_dyn``; e.g. the 016-json-fortran
// ``ucs4_str//to_unicode(def_str)`` pair).  Same std::string result and
// declared-length semantics as the view operators above — reachable only as
// free functions because neither class can name the other in a member
// signature (fstring_view is defined before fstring_dyn).  Each operand
// contributes its own LEN; never a strlen through operator const char*().
inline std::string operator+(const fstring_view& v, const fstring_dyn& d) {
    std::string result(v.data(), v.len());
    result.append(d.data(), d.len());
    return result;
}

inline std::string operator+(const fstring_dyn& d, const fstring_view& v) {
    std::string result(d.data(), d.len());
    result.append(v.data(), v.len());
    return result;
}

// ``std::string // fstring_dyn`` (and its mirror).  The std::string side is
// what a CHARACTER LITERAL becomes in a concatenation (``"_" // x`` — see
// ``cpp_ir.transform.constant_fold_string_concat``), and the owning dynamic
// string is what a deferred-length result materializes as.  The declared
// length is the authority on the dynamic side (never strlren through the
// implicit conversion), exactly as the view pair above states.
inline std::string operator+(const std::string& a, const fstring_dyn& d) {
    std::string result(a);
    result.append(d.data(), d.len());
    return result;
}

inline std::string operator+(const fstring_dyn& d, const std::string& b) {
    std::string result(d.data(), d.len());
    result.append(b);
    return result;
}

// Same pair for the OTHER deferred-length spelling: ``fortran_char`` is the
// ABI descriptor a deferred-length CHARACTER crosses an interface by (the
// local/owning sibling of ``fstring_dyn``), so the identical Fortran
// concatenation — an assumed-length CHARACTER*(*) dummy with a deferred-length
// CHARACTER — emits ``fortran_char`` on one side depending on where the value
// lives.  Without these the corpus's ``tmp = tmp + s2`` (016-json-fortran
// replace_string) has no viable operator+.  The descriptor buffer is sized to
// the DATA and is not NUL-terminated, so the length is taken from ``size()``,
// never from the implicit operator const char*().
inline std::string operator+(const fortran_char& a, const fstring_view& v) {
    std::string result(a.data() ? a.data() : "", a.size());
    result.append(v.data(), v.len());
    return result;
}

inline std::string operator+(const fstring_view& v, const fortran_char& a) {
    std::string result(v.data(), v.len());
    result.append(a.data() ? a.data() : "", a.size());
    return result;
}

// Two deferred-length CHARACTER operands: ``tmp = tmp//str`` where both are
// ``character(kind=CK,len=:), allocatable`` (016-json-fortran replace_string
// accumulates into a descriptor from a descriptor).  Neither is a view, so no
// member overload and no proxy either.
inline std::string operator+(const fortran_char& a, const fortran_char& b) {
    std::string result(a.data() ? a.data() : "", a.size());
    result.append(b.data() ? b.data() : "", b.size());
    return result;
}

inline std::string operator+(const fstring_dyn& d, const fortran_char& a) {
    std::string result(d.data(), d.len());
    result.append(a.data() ? a.data() : "", a.size());
    return result;
}

inline std::string operator+(const fortran_char& a, const fstring_dyn& d) {
    std::string result(a.data() ? a.data() : "", a.size());
    result.append(d.data(), d.len());
    return result;
}

inline std::string operator+(const fstring_dyn& a, const fstring_dyn& b) {
    std::string result(a.data(), a.len());
    result.append(b.data(), b.len());
    return result;
}

// ── Free comparison operators: const char* <cmp> fstring<N> ─────
template<size_t N>
inline bool operator==(const char* s, const fstring<N>& fs) { return fs == s; }
template<size_t N>
inline bool operator!=(const char* s, const fstring<N>& fs) { return fs != s; }
template<size_t N>
inline bool operator< (const char* s, const fstring<N>& fs) { return fs >  s; }
template<size_t N>
inline bool operator<=(const char* s, const fstring<N>& fs) { return fs >= s; }
template<size_t N>
inline bool operator> (const char* s, const fstring<N>& fs) { return fs <  s; }
template<size_t N>
inline bool operator>=(const char* s, const fstring<N>& fs) { return fs <= s; }

// ── Free comparison operators: char <cmp> fstring<N> ────────────
template<size_t N>
inline bool operator==(char c, const fstring<N>& fs) { return fs == c; }
template<size_t N>
inline bool operator!=(char c, const fstring<N>& fs) { return fs != c; }
template<size_t N>
inline bool operator< (char c, const fstring<N>& fs) { return fs >  c; }
template<size_t N>
inline bool operator<=(char c, const fstring<N>& fs) { return fs >= c; }
template<size_t N>
inline bool operator> (char c, const fstring<N>& fs) { return fs <  c; }
template<size_t N>
inline bool operator>=(char c, const fstring<N>& fs) { return fs <= c; }

// ── Free comparison operators: const char* <cmp> fstring_view ───
inline bool operator==(const char* s, const fstring_view& v) { return v == s; }
inline bool operator!=(const char* s, const fstring_view& v) { return v != s; }
inline bool operator< (const char* s, const fstring_view& v) { return v >  s; }
inline bool operator<=(const char* s, const fstring_view& v) { return v >= s; }
inline bool operator> (const char* s, const fstring_view& v) { return v <  s; }
inline bool operator>=(const char* s, const fstring_view& v) { return v <= s; }

// ── Free comparison operators: char <cmp> fstring_view ──────────
inline bool operator==(char c, const fstring_view& v) { return v == c; }
inline bool operator!=(char c, const fstring_view& v) { return v != c; }
inline bool operator< (char c, const fstring_view& v) { return v >  c; }
inline bool operator<=(char c, const fstring_view& v) { return v >= c; }
inline bool operator> (char c, const fstring_view& v) { return v <  c; }
inline bool operator>=(char c, const fstring_view& v) { return v <= c; }

// ── Free comparison operators: fstring<N> <cmp> fstring_view ───
// (reverse of fstring_view::operator==(const fstring<M>&) — always uses
// the known fixed length, never the implicit const char* conversion.)
template<size_t N>
inline bool operator==(const fstring<N>& fs, const fstring_view& v) { return v == fs; }
template<size_t N>
inline bool operator!=(const fstring<N>& fs, const fstring_view& v) { return v != fs; }
template<size_t N>
inline bool operator< (const fstring<N>& fs, const fstring_view& v) { return v >  fs; }
template<size_t N>
inline bool operator<=(const fstring<N>& fs, const fstring_view& v) { return v >= fs; }
template<size_t N>
inline bool operator> (const fstring<N>& fs, const fstring_view& v) { return v <  fs; }
template<size_t N>
inline bool operator>=(const fstring<N>& fs, const fstring_view& v) { return v <= fs; }

// ── Free comparison operators: const char* <cmp> fstring_dyn ───
inline bool operator==(const char* s, const fstring_dyn& d) { return d == s; }
inline bool operator!=(const char* s, const fstring_dyn& d) { return d != s; }
inline bool operator< (const char* s, const fstring_dyn& d) { return d >  s; }
inline bool operator<=(const char* s, const fstring_dyn& d) { return d >= s; }
inline bool operator> (const char* s, const fstring_dyn& d) { return d <  s; }
inline bool operator>=(const char* s, const fstring_dyn& d) { return d <= s; }

// ── Free comparison operators: char <cmp> fstring_dyn ──────────
inline bool operator==(char c, const fstring_dyn& d) { return d == c; }
inline bool operator!=(char c, const fstring_dyn& d) { return d != c; }
inline bool operator< (char c, const fstring_dyn& d) { return d >  c; }
inline bool operator<=(char c, const fstring_dyn& d) { return d >= c; }
inline bool operator> (char c, const fstring_dyn& d) { return d <  c; }
inline bool operator>=(char c, const fstring_dyn& d) { return d <= c; }

// ── Free comparison operators: fstring<N> <cmp> fstring_dyn ───
// (reverse of fstring_dyn::operator==(const fstring<M>&) — always uses
// the known fixed length, never the implicit const char* conversion.)
template<size_t N>
inline bool operator==(const fstring<N>& fs, const fstring_dyn& d) { return d == fs; }
template<size_t N>
inline bool operator!=(const fstring<N>& fs, const fstring_dyn& d) { return d != fs; }
template<size_t N>
inline bool operator< (const fstring<N>& fs, const fstring_dyn& d) { return d >  fs; }
template<size_t N>
inline bool operator<=(const fstring<N>& fs, const fstring_dyn& d) { return d >= fs; }
template<size_t N>
inline bool operator> (const fstring<N>& fs, const fstring_dyn& d) { return d <  fs; }
template<size_t N>
inline bool operator>=(const fstring<N>& fs, const fstring_dyn& d) { return d <= fs; }

// ── Free comparison operators: fstring_view <cmp> fstring_dyn ───
// (reverse of fstring_dyn::operator==(const fstring_view&) — without these,
// `fstring_view <cmp> fstring_dyn` would compare through the implicit
// const char* conversions, i.e. a pointer comparison.)
inline bool operator==(const fstring_view& v, const fstring_dyn& d) { return d == v; }
inline bool operator!=(const fstring_view& v, const fstring_dyn& d) { return d != v; }
inline bool operator< (const fstring_view& v, const fstring_dyn& d) { return d >  v; }
inline bool operator<=(const fstring_view& v, const fstring_dyn& d) { return d >= v; }
inline bool operator> (const fstring_view& v, const fstring_dyn& d) { return d <  v; }
inline bool operator>=(const fstring_view& v, const fstring_dyn& d) { return d <= v; }

// ── Fortran DATE/TIME intrinsic subroutines (all writable CHARACTER shapes) ──
template<typename Out, typename = decltype(make_char_out_slot(std::declval<Out&&>()))>
inline void date(Out&& d) {
    char_out_slot slot = make_char_out_slot(std::forward<Out>(d));
    date(slot.data, slot.len);
}
template<typename Out, typename = decltype(make_char_out_slot(std::declval<Out&&>()))>
inline void time(Out&& t) {
    char_out_slot slot = make_char_out_slot(std::forward<Out>(t));
    time(slot.data, slot.len);
}

// TIME — the FUNCTION form (the GNU extension ``R = TIME()``): the same
// intrinsic name is also a legacy SUBROUTINE returning the clock as text
// above, and both spellings are one table entry (``BUILTIN_ARG_STRATEGY``
// routes the CALL form).  The result is INTEGER(4) in gfortran whatever the
// compiler's default INTEGER is (see its LTIME/GMTIME/TIME doc entry), and
// it is the value LTIME/GMTIME decode.
inline f2c_i4 time() {
    return static_cast<f2c_i4>(std::time(nullptr));
}

// LTIME / GMTIME — the g77 extensions `CALL LTIME(TIME, VALUES)` and
// `CALL GMTIME(TIME, VALUES)`: VALUES(1:9) receives the fields of
// localtime(3) / gmtime(3) in that order — seconds, minutes, hours, day of
// month, months since January, years since 1900, days since Sunday, days
// since January 1, and the daylight-savings indicator — which is exactly the
// order gfortran's manual states.
//
// Both are templated on the caller's integer KINDS: TIME is a scalar whose
// width is the caller's default INTEGER (8 bytes under -i8), and VALUES is
// an array of its DECLARED kind, so a fixed f2c_i4* wrote 4 of every 8 bytes
// and left the high halves zero (the same defect idate/itime were fixed for).
namespace detail {
template<typename S, typename V, typename TmFn>
inline void ltime_gmtime(S* time_val, V* values, TmFn tm_of) {
    std::time_t t = static_cast<std::time_t>(*time_val);
    std::tm* tm = tm_of(&t);
    if (tm == nullptr) {
        return;
    }
    values[0] = static_cast<V>(tm->tm_sec);
    values[1] = static_cast<V>(tm->tm_min);
    values[2] = static_cast<V>(tm->tm_hour);
    values[3] = static_cast<V>(tm->tm_mday);
    values[4] = static_cast<V>(tm->tm_mon);
    values[5] = static_cast<V>(tm->tm_year);
    values[6] = static_cast<V>(tm->tm_wday);
    values[7] = static_cast<V>(tm->tm_yday);
    values[8] = static_cast<V>(tm->tm_isdst);
}
} // namespace detail

template<typename S, typename V>
inline void ltime(S* time_val, V* values) {
    detail::ltime_gmtime(time_val, values, [](std::time_t* t) {
        return std::localtime(t);
    });
}
template<typename S, typename V>
inline void gmtime(S* time_val, V* values) {
    detail::ltime_gmtime(time_val, values, [](std::time_t* t) {
        return std::gmtime(t);
    });
}

// DATE_AND_TIME — Fortran 90/95 intrinsic subroutine
// CALL DATE_AND_TIME(DATE, TIME, ZONE, VALUES)
// DATE: CHARACTER*8, returns CCYYMMDD
// TIME: CHARACTER*10, returns hhmmss.sss
// ZONE: CHARACTER*5, returns +/-hhmm
// VALUES: INTEGER(8), returns [year, month, day, tz_min, hour, min, sec, msec]
// The CHARACTER actual arguments are fixed-length Fortran strings (no NUL
// slot): each result is written through fstring_view assignment —
// left-justified, blank-padded or truncated to the actual length — never a
// NUL-terminated C-string write into the fixed-length buffer.
template<typename V>
inline void date_and_time(f2c::fstring_view& date, f2c::fstring_view& time,
                          f2c::fstring_view& zone, V* values) {
    auto now = std::chrono::system_clock::now();
    std::time_t t = std::chrono::system_clock::to_time_t(now);
    std::tm* tm = std::localtime(&t);
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        now - std::chrono::system_clock::from_time_t(t)).count();
    char buf[16];
    std::strftime(buf, sizeof(buf), "%Y%m%d", tm);
    date = buf;
    std::strftime(buf, sizeof(buf), "%H%M%S", tm);
    std::snprintf(buf + 6, sizeof(buf) - 6, ".%03d", static_cast<int>(ms));
    time = buf;
    int tz_min = static_cast<int>(tm->tm_gmtoff / 60);
    int abs_min = std::abs(tz_min);
    std::snprintf(buf, sizeof(buf), "%+03d%02d", tz_min / 60, abs_min % 60);
    zone = buf;
    values[0] = static_cast<V>(tm->tm_year + 1900);
    values[1] = static_cast<V>(tm->tm_mon + 1);
    values[2] = static_cast<V>(tm->tm_mday);
    values[3] = static_cast<V>(tz_min);
    values[4] = static_cast<V>(tm->tm_hour);
    values[5] = static_cast<V>(tm->tm_min);
    values[6] = static_cast<V>(tm->tm_sec);
    values[7] = static_cast<V>(ms);
}

// Fixed-length CHARACTER actual arguments (the common case): view the fstring
// buffers and delegate to the shared core above — same fixed-length semantics.
template<std::size_t ND, std::size_t NT, std::size_t NZ, typename V>
inline void date_and_time(f2c::fstring<ND>& date, f2c::fstring<NT>& time,
                          f2c::fstring<NZ>& zone, V* values) {
    f2c::fstring_view dv(date.data(), ND);
    f2c::fstring_view tv(time.data(), NT);
    f2c::fstring_view zv(zone.data(), NZ);
    date_and_time(dv, tv, zv, values);
}

template<typename V = f2c_i4>
inline void date_and_time(char_out_slot date, char_out_slot time,
                          char_out_slot zone, V* values) {
    auto now = std::chrono::system_clock::now();
    std::time_t t = std::chrono::system_clock::to_time_t(now);
    std::tm* tm = std::localtime(&t);
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        now - std::chrono::system_clock::from_time_t(t)).count();
    char buf[16];
    if (date.present && date.data && date.len > 0) {
        std::strftime(buf, sizeof(buf), "%Y%m%d", tm);
        f2c::fstring_view(date.data, date.len) = buf;
    }
    if (time.present && time.data && time.len > 0) {
        std::strftime(buf, sizeof(buf), "%H%M%S", tm);
        std::snprintf(buf + 6, sizeof(buf) - 6, ".%03d", static_cast<int>(ms));
        f2c::fstring_view(time.data, time.len) = buf;
    }
    int tz_min = static_cast<int>(tm->tm_gmtoff / 60);
    if (zone.present && zone.data && zone.len > 0) {
        int abs_min = std::abs(tz_min);
        std::snprintf(buf, sizeof(buf), "%+03d%02d", tz_min / 60, abs_min % 60);
        f2c::fstring_view(zone.data, zone.len) = buf;
    }
    if (values != nullptr) {
        values[0] = static_cast<V>(tm->tm_year + 1900);
        values[1] = static_cast<V>(tm->tm_mon + 1);
        values[2] = static_cast<V>(tm->tm_mday);
        values[3] = static_cast<V>(tz_min);
        values[4] = static_cast<V>(tm->tm_hour);
        values[5] = static_cast<V>(tm->tm_min);
        values[6] = static_cast<V>(tm->tm_sec);
        values[7] = static_cast<V>(ms);
    }
}

// IDATE — g77 extension, returns day/month/year as INTEGER(3)
// CALL IDATE(m)  →  m = [day, month, year]
// Year semantics differ by compiler: gfortran fills the FULL year
// (4 digits, e.g. 2026 — "The year has four significant digits" per
// the GNU Fortran manual), while ifort's g77-compatible library
// returns the 2-digit year.  Generated code defines F2C_COMPILER_*,
// so branch on it exactly like io.h / stop.h do for other compiler
// differences.
// IDATE(m) fills m(1:3) with day, month, year.  The element type is the
// DECLARED integer kind — 8 bytes under -i8 — so the array is templated
// rather than cast to f2c_i4 (which wrote 4 of every 8 bytes and left the
// high halves zero, so DATE(3) read 26*2^32 >> ... instead of the year).
template<typename T>
inline void idate(T* arr) {
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    arr[0] = static_cast<T>(tm->tm_mday);       // day (1-31)
    arr[1] = static_cast<T>(tm->tm_mon + 1);    // month (1-12)
#ifdef F2C_COMPILER_GFORTRAN
    arr[2] = static_cast<T>(tm->tm_year + 1900); // year (full, 4 digits)
#else
    arr[2] = static_cast<T>((tm->tm_year + 1900) % 100); // year (2-digit)
#endif
}

// ITIME — g77 extension, returns hour/minute/second as INTEGER(3)
// CALL ITIME(t)  →  t = [hour, minute, second]
// The elements are the caller's DECLARED integer kind — 8 bytes under -i8 —
// so the array is templated: casting to f2c_i4* wrote 4 of every 8 bytes and
// left the high halves zero (the same defect as idate()).
template<typename T>
inline void itime(T* arr) {
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    arr[0] = static_cast<T>(tm->tm_hour);
    arr[1] = static_cast<T>(tm->tm_min);
    arr[2] = static_cast<T>(tm->tm_sec);
}

// ── TRIM() — free function for Fortran TRIM intrinsic ──
// The overload set IS the authority for which CHARACTER representations
// TRIM accepts, and it must enumerate every one the pipeline produces as a
// TRIM argument.  It did not: ADJUSTL/ADJUSTR, REPEAT, concatenation and
// every intrinsic whose result LEN is an expression over its arguments
// return ``std::string``, and a section (``str(1:3)``) is a
// ``substr_proxy<S>`` — so the first TRIM of either failed to compile
// ("no matching function for call to 'trim(std::string)'"), taking the
// whole statement with it.  Both are served by ONE overload, exactly as
// ADJUSTL/ADJUSTR above are: a proxy hands its value over through its own
// ``operator std::string`` (``str()`` — the window, never the owner's
// trailing bytes), so an argument-shaped overload set stays one route per
// representation instead of a second spelling per intrinsic.  The trimmed
// length is read from ``len_trim`` — the same authority the ``fstring``
// overloads read through their ``len_trim()`` member.
inline std::string trim(const std::string& s) {
    return s.substr(0, len_trim<size_t>(s));
}
// The fixed-length CHARACTER buffer: its own ``len_trim()``, no copy of the
// rule.  (fstring<N> has no ``operator std::string`` that could reach the
// overload above — it converts through ``operator const char*`` and would
// ``strlen`` past the non-NUL-terminated storage.)
inline fstring_view trim(const fstring_view& s) {
    return s.trim();
}
inline std::string trim(const fstring_dyn& s) {
    return s.trim();
}
inline std::string trim(const fortran_char& s) {
    return s.trim();
}
template<size_t N>
inline std::string trim(const fstring<N>& s) {
    return std::string(s.data(), s.len_trim());
}

// ── REPEAT (STRING, NCOPIES) (F2018 16.9.163) ──
// The result is a CHARACTER whose length is NCOPIES*LEN(STRING) — a
// runtime length, so the result is the dynamic string.  It was a NAME with
// no implementation at all (``repeat("ab", 2)`` did not compile), which is
// how the missing representation showed up; the intrinsic exists for
// every runtime string type, exactly like ``trim`` above.
//
// NCOPIES <= 0 gives a zero-length result, which this returns directly:
// the loop below would otherwise be correct but build the string one
// character at a time for nothing.
inline std::string repeat(const std::string& s, f2c_i4 ncopies) {
    std::string result;
    if (ncopies <= 0) return result;
    result.reserve(s.size() * static_cast<size_t>(ncopies));
    for (f2c_i4 i = 0; i < ncopies; ++i) result += s;
    return result;
}

inline std::string repeat(const fstring_view& s, f2c_i4 ncopies) {
    return repeat(std::string(s.data(), s.len()), ncopies);
}

template<size_t N>
inline std::string repeat(const fstring<N>& s, f2c_i4 ncopies) {
    return repeat(std::string(s.data(), s.len()), ncopies);
}

inline std::string repeat(const fstring_dyn& s, f2c_i4 ncopies) {
    return repeat(std::string(s.data(), s.size()), ncopies);
}

// A single CHARACTER — the value ``CHAR``/``ACHAR`` compute as a bare
// ``char`` (see the runtime table's entry for them).  Without this overload a
// repeated CHARACTER(1) value had no candidate at all (measured:
// ``repeat(achar(i), 3)`` in a character PARAMETER,
// gap_dg_simplify_eoshift_1).  The value is the one-character string, which is
// exactly what CHARACTER(LEN=1) means.
inline std::string repeat(char s, f2c_i4 ncopies) {
    return repeat(std::string(1, s), ncopies);
}

// Deferred-length CHARACTER ALLOCATABLE (the scalar ABI descriptor — the same
// receiver ``trim`` above takes).  ``size()`` is the allocated length.
inline std::string repeat(const fortran_char& s, f2c_i4 ncopies) {
    return repeat(std::string(s.data(), s.size()), ncopies);
}

// ── substr_proxy: the definitions that need a complete string type ──
// The proxy is defined before every string class it wraps, so anything that
// names one of those types in its BODY must be defined here, after them.
// Giving a section the same operations its std::string predecessor had is
// the point: the source writes ``a(1:2) // b(2:6)``, and the translated
// line has to keep saying that.
template<typename S>
substr_proxy<S>& substr_proxy<S>::operator=(const fstring_view& s) {
    write(s.data(), s.size());
    return *this;
}

// Fortran ``//`` concatenation on a section.  The result is a VALUE (a new
// string), which is what concatenation means.  Operands are matched by a
// proxy DETECTOR rather than by owner type: a section of a CHARACTER(3) and
// one of a CHARACTER(7) are different ``substr_proxy<S>`` instantiations,
// and the source mixes them freely (``a(1:2) // c(2:6)``), so keying on S
// would leave that case with no viable overload and make the same-owner case
// ambiguous.
template<typename X> struct _is_substr_proxy : std::false_type {};
template<typename S> struct _is_substr_proxy<substr_proxy<S>> : std::true_type {};
template<typename X>
inline constexpr bool _is_substr_proxy_v = _is_substr_proxy<std::decay_t<X>>::value;

// A proxy, or any string type convertible to std::string (fstring<N>,
// fstring_view, fstring_dyn, std::string, a literal).
template<typename X, typename = void>
struct _is_strish : std::false_type {};
template<typename X>
struct _is_strish<X, std::void_t<decltype(std::string(std::declval<const X&>()))>>
    : std::true_type {};
template<typename X>
inline constexpr bool _is_strish_v =
    _is_strish<std::decay_t<X>>::value || is_fstring_like_v<std::decay_t<X>>;

// A fixed-length CHARACTER buffer: it knows its own element pointer and its
// declared length (fstring<N>, fstring_view, fortran_char, ...).
template<typename X, typename = void>
struct _has_data_and_size : std::false_type {};
template<typename X>
struct _has_data_and_size<X, std::void_t<decltype(std::declval<const X&>().data()),
                                         decltype(std::declval<const X&>().size())>>
    : std::true_type {};

// One concatenation operand, as characters.
//
// Fortran CHARACTER storage is space-padded and NOT NUL-terminated, so
// ``std::string(x)`` on such a buffer runs ``strlen`` PAST the end of the
// declaration and picks up whatever follows it in memory.  Measured: a
// ``fstring<6>`` holding 'DISP6 ' converted to SEVEN characters, and a
// 1-byte COMMON member to zero of them, because the byte after it happened
// to be NUL.  That made ``RFDIR(1:LENR)//pthsep//MB6`` yield
// '/a/b/rfDISP6' instead of '/a/b/rf/DISP6' -- and, being an out-of-bounds
// read, it gave DIFFERENT answers in two builds of the same source.
//
// The declared length is the authority: it is what Fortran defines the
// value's width to be, and each of these types already carries it.  A
// proxy answers through its own str(), and a bare std::string / char
// literal / char has no padding to get wrong.
template<typename X>
inline std::string _concat_operand(const X& x) {
    if constexpr (std::is_same_v<std::decay_t<X>, char>) {
        // A one-character CHARACTER value (the CHAR/ACHAR mapping).
        return std::string(1, x);
    } else if constexpr (_is_substr_proxy_v<X>) {
        return x.str();
    } else if constexpr (is_scalar_ptr<std::decay_t<X>>::value) {
        return x.ptr_ ? _concat_operand(*x.ptr_) : std::string();
    } else if constexpr (_has_data_and_size<std::decay_t<X>>::value) {
        return x.data() ? std::string(x.data(), x.size()) : std::string();
    } else {
        return std::string(x);
    }
}

// A CHARACTER value in its VALUE form (``std::string``), for a context that
// must hold several CHARACTER spellings under ONE C++ type — the
// ``std::pair`` terms of the MIN/MAX optional-argument reduction, where a
// literal, an ``fstring<N>`` and an assumed-length view all appear side by
// side.  The declared length is the authority, exactly as for ``//`` (see
// ``_concat_operand``); this is its public spelling.
template<typename X>
inline std::string char_value(const X& x) {
    return _concat_operand(x);
}

// ── MAX / MIN over CHARACTER operands (F2018 16.9.135 / 16.9.168) ──
//
// The generic reduction is type-directed: MAX(A, B) is generic over the
// arguments' type, and for CHARACTER the result is the argument that sorts
// last (MAX) or first (MIN) in the collating sequence (10.1.5.2.1).  The
// numeric helpers cannot serve — ``f2c::max_double`` takes two doubles, and a
// CHARACTER argument has no such conversion — so the character family is
// its own pair, named by the SAME table that names the numeric ones
// (``intrinsics.TYPE_DIRECTED_INTRINSICS``'s ``"char"`` key).
//
// The result is a ``std::string`` of the chosen operand's characters: the
// Fortran result has the operands' common length, and every string
// representation here carries its own — so a caller that assigns the value
// into an ``fstring<N>`` gets the padding/truncation every other CHARACTER
// assignment applies.
//
// CHARACTER operands are compared AFTER both are padded with blanks to their
// common length (F2018 10.1.5.2.1), and the RESULT is at that length too.  A
// plain ``std::string`` comparison is a prefix comparison instead: ``"" < " "``
// is true, so ``MIN("", " ")`` answered the zero-length string where the
// reference answers the one-blank one (measured: gap_dg_minmax_char_1 STOP 19).
inline std::string _str_common_len(const std::string& s, std::size_t n) {
    std::string r = s;
    if (r.size() < n) r.resize(n, ' ');
    return r;
}
template<typename A, typename B,
         std::enable_if_t<(_is_strish_v<A> || _is_substr_proxy_v<A>)
                          && (_is_strish_v<B> || _is_substr_proxy_v<B>), int> = 0>
inline std::string max_str(const A& a, const B& b) {
    const std::string x0 = _concat_operand(a);
    const std::string y0 = _concat_operand(b);
    const std::size_t n = x0.size() > y0.size() ? x0.size() : y0.size();
    const std::string x = _str_common_len(x0, n);
    const std::string y = _str_common_len(y0, n);
    return y > x ? y : x;
}
// MAX/MIN take TWO OR MORE arguments (F2018 16.9.135 / 16.9.168: "a1, a2,
// ..., an" with n >= 2), exactly like the numeric family's variadic overloads
// and by the same rule — the result is the argument that sorts last (MAX) or
// first (MIN).  Without these, a three-argument CHARACTER MIN had no
// candidate (measured: gap_dg_minmax_char_1's ``min("bar", "foo", sp)``).
template<typename A, typename B, typename... Args,
         std::enable_if_t<(_is_strish_v<A> || _is_substr_proxy_v<A>)
                          && (_is_strish_v<B> || _is_substr_proxy_v<B>), int> = 0>
inline std::string max_str(const A& a, const B& b, const Args&... rest) {
    std::string r = max_str(a, b);
    ((r = max_str(r, rest)), ...);
    return r;
}
template<typename A, typename B,
         std::enable_if_t<(_is_strish_v<A> || _is_substr_proxy_v<A>)
                          && (_is_strish_v<B> || _is_substr_proxy_v<B>), int> = 0>
inline std::string min_str(const A& a, const B& b) {
    const std::string x0 = _concat_operand(a);
    const std::string y0 = _concat_operand(b);
    const std::size_t n = x0.size() > y0.size() ? x0.size() : y0.size();
    const std::string x = _str_common_len(x0, n);
    const std::string y = _str_common_len(y0, n);
    return y < x ? y : x;
}
template<typename A, typename B, typename... Args,
         std::enable_if_t<(_is_strish_v<A> || _is_substr_proxy_v<A>)
                          && (_is_strish_v<B> || _is_substr_proxy_v<B>), int> = 0>
inline std::string min_str(const A& a, const B& b, const Args&... rest) {
    std::string r = min_str(a, b);
    ((r = min_str(r, rest)), ...);
    return r;
}

// ── MAX/MIN over terms that may be ABSENT (F2018 16.9.135 / 16.9.168) ──
// An absent OPTIONAL argument is ignored by the reduction, which no
// by-value helper can express (there is no neutral element: MAX(-5, absent)
// is -5, not max(-5, 0)).  The numeric form lives in ``intrinsics.h``; the
// CHARACTER form is stated here because its result must ALSO be padded to
// the operands' common length (10.1.5.2.1) — comparing the terms at their
// own lengths would answer a short operand as the winner and hand the
// callee a value narrower than the Fortran result.
inline std::string max_optional(
        std::initializer_list<std::pair<bool, std::string>> terms) {
    std::size_t n = 0;
    for (const auto& t : terms)
        if (t.first && t.second.size() > n) n = t.second.size();
    bool first = true;
    std::string result;
    for (const auto& t : terms) {
        if (!t.first) continue;
        const std::string v = _str_common_len(t.second, n);
        if (first) { result = v; first = false; }
        else if (v > result) result = v;
    }
    return result;
}
inline std::string min_optional(
        std::initializer_list<std::pair<bool, std::string>> terms) {
    std::size_t n = 0;
    for (const auto& t : terms)
        if (t.first && t.second.size() > n) n = t.second.size();
    bool first = true;
    std::string result;
    for (const auto& t : terms) {
        if (!t.first) continue;
        const std::string v = _str_common_len(t.second, n);
        if (first) { result = v; first = false; }
        else if (v < result) result = v;
    }
    return result;
}

template<typename A, typename B,
         std::enable_if_t<(_is_substr_proxy_v<A> || _is_strish_v<A>)
                          && (_is_substr_proxy_v<B> || _is_strish_v<B>)
                          && (_is_substr_proxy_v<A> || _is_substr_proxy_v<B>), int> = 0>
inline std::string operator+(const A& a, const B& b) {
    std::string lhs = _concat_operand(a);
    return lhs + _concat_operand(b);
}

// ── MERGE(tsource, fsource, mask) on CHARACTER sources ────────
//
// F2018 16.9.113: the result is the chosen source, padded to the common
// length — and the standard requires both sources to have that same
// length, so a conforming program needs no padding here.  The numeric
// template in ``intrinsics.h`` cannot serve: its two parameters share one
// template argument, and the CHARACTER spellings the lowering emits for
// the sources differ (`const char*` for a literal, ``fstring<N>`` for a
// variable), so deduction fails.  This non-template overload is then the
// only viable candidate and yields the ``std::string`` the surrounding
// concatenation works in.
template<typename L>
inline std::enable_if_t<is_f2c_logical<std::decay_t<L>>::value
                        || std::is_same_v<std::decay_t<L>, bool>,
                        std::string>
merge(const char* tsource, const char* fsource, const L& mask) {
    return static_cast<bool>(mask) ? std::string(tsource)
                                   : std::string(fsource);
}

// ``fortran_char`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines for a deferred-length ALLOCATABLE CHARACTER
// (common.h's ``is_abi_descriptor`` explains why that must cross the ABI by
// address rather than by its data field).
template <>
struct is_abi_descriptor<fortran_char> : std::true_type {};

// Definition of the whole-array substring write declared above (``arr`` and
// the element accessors are complete by the time this header's includes reach
// array_v2.h; the template is instantiated in the generated TU).
// ``const Arr&`` deliberately: the argument is the DESIGNATOR the statement
// names, and a SECTION of it (``b(1:3)(i:i)``, ``a(:,:)(i:i)``) lowens to a
// temporary section handle whose elements are still the caller's — the same
// "const reference, writable elements" contract the I/O views state.  The
// walk is the flat one (``flat_elem``), the interface every container here
// carries, so a rank-N section is handled by the same loop.
// Is the right-hand side an ARRAY (conformable element by element) rather
// than a single CHARACTER value?  ``flat_elem`` is the element accessor every
// container here carries, and asking for the RESULT of calling it is what
// tells a container apart from a string.
template <typename V, typename = void>
struct _ws_has_flat : std::false_type {};
template <typename V>
struct _ws_has_flat<V, std::void_t<decltype(
    std::declval<const V&>().flat_elem(0))>> : std::true_type {};

// ``a(:)(i:j) = expr``.  ONE definition for both RHS shapes, because they are
// the same statement: a scalar value broadcasts to every selected element,
// while an ARRAY value assigns element by element (F2018 10.2.5) — the k-th
// value's characters go to the k-th selected element's window.  Two overloads
// for the two shapes were ambiguous on an array of CHARACTER (a value that is
// also a ``std::string``-convertible class), so the choice is made inside.
template <typename Arr, typename Val,
          std::enable_if_t<!std::is_arithmetic_v<std::decay_t<Val>>,
                           int>>
inline void write_substr_all(const Arr& a, int lo, int hi, const Val& value) {
    // The element is WRITTEN, while the designator arrives by const reference
    // (a section handle is a temporary).  The elements are the caller's own —
    // the same "const view, writable elements" contract the I/O views state.
    //
    // TWO element kinds reach here, and the difference is the CONTAINER's:
    // ``arr``'s ``flat_elem`` is a REFERENCE into its storage (the const_cast
    // is what makes the const designator writable), while a CHARACTER view's
    // is a VALUE — an ``fstring_view`` proxy that already aliases the
    // caller's characters.  The write is the same; only the binding differs.
    auto _store = [&](auto& elem, int i) {
        int end = hi;
        if (end < 0) end = static_cast<int>(elem.len());
        if constexpr (_ws_has_flat<Val>::value) {
            elem.write_substr(static_cast<std::size_t>(lo),
                              static_cast<std::size_t>(end),
                              value.flat_elem(i));
        } else {
            elem.write_substr(static_cast<std::size_t>(lo),
                              static_cast<std::size_t>(end), value);
        }
    };
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; ++i) {
        if constexpr (std::is_reference_v<decltype(a.flat_elem(0))>) {
            using _Elem = std::remove_cv_t<std::remove_reference_t<
                decltype(a.flat_elem(0))>>;
            _store(const_cast<_Elem&>(a.flat_elem(i)), i);
        } else {
            auto elem = a.flat_elem(i);
            _store(elem, i);
        }
    }
}

template <typename Arr>
inline void write_substr_all(const Arr& a, int lo, int hi, char value) {
    auto _store = [&](auto& elem) {
        int end = hi;
        if (end < 0) end = static_cast<int>(elem.len());
        elem.write_substr(static_cast<std::size_t>(lo),
                          static_cast<std::size_t>(end),
                          std::string(1, value));
    };
    const int n = static_cast<int>(a.size());
    for (int i = 0; i < n; ++i) {
        if constexpr (std::is_reference_v<decltype(a.flat_elem(0))>) {
            using _Elem = std::remove_cv_t<std::remove_reference_t<
                decltype(a.flat_elem(0))>>;
            _store(const_cast<_Elem&>(a.flat_elem(i)));
        } else {
            auto elem = a.flat_elem(i);
            _store(elem);
        }
    }
}

// ── The READ half of the same statement ─────────────────────────────
// ``s(:)(i:j)`` written where a VALUE is needed (``exprs(:)(1:1) == al``,
// ``pack(w(:,:)(2:3), mask)``).  F2018 R918 makes the designator an
// array-section, so the range applies to EVERY selected element and the
// result has the section's shape — it is an ARRAY of CHARACTER, not one
// substring.  The width after a substring is a run-time fact for every
// string class whose ``len()`` is (``fstring_view``, ``fstring_dyn``,
// ``fortran_char``), so the elements materialize as owning runtime-length
// strings.  ``hi < 0`` is the elided upper bound and resolves to the
// element's own last character — the same marker ``write_substr_all``
// reads for the write form, so the two halves agree on it.
// One element's substring as an owning runtime-length string.
//
// The element's WIDTH is asked of its own type first (every string class
// states ``len()``), but the element type is not always able to answer: a
// CHARACTER array whose LEN is a runtime value carries the zero-length
// MARKER ``fstring<0>`` as its element type, and that marker's ``len()`` is
// 0 for every element — so the characters were never read, whatever the
// array said.  The width then belongs to the ARRAY (its descriptor records
// the real span), which is what the caller passes here as *width*.
template <typename E>
inline fstring_dyn _elem_substr_of(const E& e, int lo, int hi,
                                   int width = -1) {
    const int len = width >= 0 ? width : static_cast<int>(e.len());
    const int end = hi < 0 ? len : hi;
    const char* p = e.data();
    const int b = lo > 0 ? lo - 1 : 0;
    const int n = end > b ? end - b : 0;
    fstring_dyn r(static_cast<std::size_t>(n));
    if (n > 0) std::memcpy(r.data(), p + b, static_cast<std::size_t>(n));
    return r;
}

// The array's own element width, or -1 when its element TYPE states it.
// Structural: an object that records a span answers ``elem_len_bytes``
// (the descriptor and its section do), and its elements are then the
// zero-length marker that cannot answer for itself.
template <typename A, typename = void>
struct _elem_width_of : std::integral_constant<int, -1> {};
template <typename A>
struct _elem_width_of<A, std::void_t<
    decltype(std::declval<const A&>().elem_len_bytes())>>
    : std::integral_constant<int, 0> {};

template <typename A>
inline int _elem_width(const A& a) {
    if constexpr (_elem_width_of<A>::value == 0)
        return static_cast<int>(a.elem_len_bytes());
    else
        return -1;
}

template <typename Arr>
inline arr<fstring_dyn, 1> elem_substr(const Arr& a, int lo, int hi) {
    const int n = static_cast<int>(a.size());
    const int w = _elem_width(a);
    arr<fstring_dyn, 1> r(n);
    for (int i = 0; i < n; ++i)
        r.flat_elem(i) = _elem_substr_of(a.flat_elem(i), lo, hi, w);
    return r;
}

// The RANK-PRESERVING form: a section of a rank-N array is itself rank-N
// (F2018 9.5.3.2), and a consumer that needs that shape — ``transpose``,
// ``pack`` with a MASK of the same rank, ``spread`` — cannot use the flat
// materialization.  The rank is the operand's own (``_f2c_rank``, the
// interface every container here shares), so one definition covers them.
template <typename Arr, int R = std::decay_t<Arr>::_f2c_rank,
          std::enable_if_t<(R > 1), int> = 0>
inline arr<fstring_dyn, R> elem_substr_ranked(const Arr& a, int lo, int hi) {
    auto src = a.to_arr_ranked();
    std::array<int, R> dims{};
    for (int d = 0; d < R; ++d) dims[d] = src.extent(d);
    arr<fstring_dyn, R> r(dims);
    const int n = src.capacity();
    // The width comes from the OPERAND, before the rank-preserving
    // materialization: ``to_arr_ranked`` produces an element type of its own,
    // and the recorded span is the operand's fact (see ``_elem_width``).
    const int w = _elem_width(a);
    for (int i = 0; i < n; ++i)
        r.flat_elem(i) = _elem_substr_of(src.flat_elem(i), lo, hi, w);
    return r;
}

template <typename Arr>
inline arr<fstring_dyn, 1> elem_substr_from(const Arr& a, int lo) {
    return elem_substr(a, lo, -1);
}

template <typename Arr, int R = std::decay_t<Arr>::_f2c_rank,
          std::enable_if_t<(R > 1), int> = 0>
inline arr<fstring_dyn, R> elem_substr_from_ranked(const Arr& a, int lo) {
    return elem_substr_ranked(a, lo, -1);
}

// The WRITE-THROUGH view of that designator: ``write(cdate(:)(1:4), ...)``
// addresses every selected element's character window, and each one is a
// plain ``(pointer, width)`` record the I/O runtime already understands
// (``sprintf_array`` / ``sscanf_array`` read ``data()`` and ``capacity()``).
// A VIEW, not a materialized array: an internal WRITE's result is the
// statement's effect, so a temporary copy would discard it.
template <typename Sec>
struct elem_substr_view {
    static constexpr bool _f2c_is_array_section = true;
    static constexpr int _f2c_rank = 1;
    Sec _sec;
    int _lo;
    int _hi;
    elem_substr_view(Sec sec, int lo, int hi)
        : _sec(std::move(sec)), _lo(lo), _hi(hi) {}

    struct window {
        char* _p;
        size_t _cap;
        char* data() { return _p; }
        const char* data() const { return _p; }
        size_t capacity() const { return _cap; }
        size_t len() const { return _cap; }
        fstring_view trim() const {
            size_t i = _cap;
            while (i > 0 && _p[i - 1] == ' ') --i;
            return fstring_view(_p, i);
        }
    };

    int size() const { return static_cast<int>(_sec.size()); }
    int rank() const { return 1; }
    int extent(int d) const { return d == 0 ? size() : 0; }
    size_t elem_len() const { return size() > 0 ? flat_elem(0).capacity() : 0; }
    // ``flat_elem`` is the interface the I/O runtime walks (the same one
    // every container here states).  Const, because the runtime's read side
    // takes the target by const reference; the elements it names are the
    // caller's, so the window is writable either way.
    window flat_elem(int i) const {
        decltype(auto) el = _sec.flat_elem(i);
        const int end = _hi < 0 ? static_cast<int>(el.len()) : _hi;
        const int lo = _lo > 0 ? _lo : 1;
        const size_t count = end >= lo ? static_cast<size_t>(end - lo + 1) : 0;
        return window{const_cast<char*>(el.data()) + (static_cast<size_t>(lo) - 1),
                      count};
    }
    fstring_view operator()(int i) const {
        auto w = flat_elem(i - 1);
        return fstring_view(w.data(), w.capacity());
    }
    arr<fstring_dyn, 1> to_arr() const {
        const int n = size();
        arr<fstring_dyn, 1> r(std::array<int, 1>{n});
        fstring_dyn* dst = r.data();
        for (int i = 0; i < n; ++i) {
            auto w = flat_elem(i);
            dst[i] = fstring_dyn(std::string(w.data(), w.capacity()));
        }
        return r;
    }
    template <typename Val>
    elem_substr_view& operator=(const Val& rhs) {
        elem_substr_write(_sec, _lo, _hi, rhs);
        return *this;
    }
};

template<typename Sec>
struct array_traits<elem_substr_view<Sec>> {
    using _ev = elem_substr_view<Sec>;
    static constexpr bool is_array = true;
    using value_type = fstring_dyn;
    static constexpr int static_parent_rank = 1;
    static constexpr int static_result_rank = 1;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable = true;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const _ev&) { return 1; }
    static std::size_t size(const _ev& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _ev& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const _ev&, int) { return 1; }
    static bool runtime_contiguous(const _ev&) { return false; }
    static fstring_dyn flat_elem(const _ev& a, std::size_t i) {
        auto w = a.flat_elem(static_cast<int>(i));
        return fstring_dyn(std::string(w.data(), w.capacity()));
    }
    static typename _ev::window flat_elem_mut(_ev& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<fstring_dyn, 1> copy_owned_flat(const _ev& a) { return a.to_arr(); }
};

template <typename R = f2c_i4, typename Sec>
inline R len(const elem_substr_view<Sec>& v) {
    return static_cast<R>(v.elem_len());
}

template <typename Sec>
inline size_t char_array_elem_len(const elem_substr_view<Sec>& v) {
    return v.elem_len();
}

// The WRITE half of that same designator: ``s(:)(i:j) = v``.  The range
// applies to every selected element of the SECTION (a writable section
// handle) and each element takes the corresponding value's characters —
// space-padding/truncating to the element's own width, the runtime's one
// rule (``write_substr``).  ``hi < 0`` is the elided upper bound, resolved
// per element exactly as in the read form.
template <typename T, typename = void>
struct _f2c_has_flat_elem : std::false_type {};
template <typename T>
struct _f2c_has_flat_elem<T, std::void_t<decltype(std::declval<const T&>().flat_elem(0))>>
    : std::true_type {};

template <typename T, typename = void>
struct _f2c_has_data_len : std::false_type {};
template <typename T>
struct _f2c_has_data_len<
    T, std::void_t<decltype(std::declval<const T&>().data()),
                   decltype(std::declval<const T&>().len())>>
    : std::true_type {};

template <typename T, typename = void>
struct _f2c_has_data_size : std::false_type {};
template <typename T>
struct _f2c_has_data_size<
    T, std::void_t<decltype(std::declval<const T&>().data()),
                   decltype(std::declval<const T&>().size())>>
    : std::true_type {};

template <typename Sec, typename Val>
inline void elem_substr_write(Sec&& sec, int lo, int hi, const Val& vals) {
    const int n = static_cast<int>(sec.size());
    if constexpr (_f2c_has_flat_elem<Val>::value) {
        // Snapshot before writing so aliased RHS sections (e.g. c(:)(1:2) = c(:)(2:3))
        // see pre-assignment values per Fortran whole-statement semantics.
        const int nv = std::min(n, static_cast<int>(vals.size()));
        std::vector<std::string> snap;
        snap.reserve(nv > 0 ? static_cast<std::size_t>(nv) : 0);
        for (int i = 0; i < nv; ++i) {
            decltype(auto) v = vals.flat_elem(i);
            snap.emplace_back(v.data(), static_cast<std::size_t>(v.len()));
        }
        for (int i = 0; i < nv; ++i) {
            decltype(auto) elem = sec.flat_elem(i);
            const int end = hi < 0 ? static_cast<int>(elem.len()) : hi;
            elem.write_substr(static_cast<std::size_t>(lo),
                              static_cast<std::size_t>(end),
                              snap[i].data(), snap[i].size());
        }
    } else {
        std::string rhs;
        if constexpr (_f2c_has_data_len<Val>::value) {
            rhs.assign(vals.data(), static_cast<std::size_t>(vals.len()));
        } else if constexpr (_f2c_has_data_size<Val>::value) {
            rhs.assign(vals.data(), static_cast<std::size_t>(vals.size()));
        } else if constexpr (std::is_same_v<std::decay_t<Val>, char>) {
            rhs.assign(1, vals);
        } else {
            rhs = vals ? vals : "";
        }
        for (int i = 0; i < n; ++i) {
            decltype(auto) elem = sec.flat_elem(i);
            const int end = hi < 0 ? static_cast<int>(elem.len()) : hi;
            elem.write_substr(static_cast<std::size_t>(lo),
                              static_cast<std::size_t>(end),
                              rhs.data(), rhs.size());
        }
    }
}

// The same copy-back when the callee's values live in a FLAT copy-in buffer:
// an element that OWNS its characters (``fstring_dyn``) is not contiguous
// storage, so the descriptor was built over a flat copy (``char_array_flat``)
// and THAT object holds the callee's writes.  ``elem`` is the element width
// the copy was made with — the descriptor's own span.
template <typename Sec>
inline void elem_substr_write_flat(Sec&& sec, int lo, int hi,
                                   const fstring_dyn& buf, size_t elem) {
    const int n = static_cast<int>(sec.size());
    for (int i = 0; i < n; ++i) {
        // ``decltype(auto)``, not ``auto&``: a container whose element accessor
        // returns BY VALUE for a run-time-width CHARACTER (``ptr_array``'s
        // packed arm hands back an ``fstring_view`` built at a byte offset —
        // see ``_elem_at``) cannot bind an ``auto&``, and the whole
        // ``elem_substr_write_flat`` instantiation then failed to compile
        // (measured: gap_dg_actual_array_subref).  Both arms write through the
        // object they name, so the store below is unchanged.
        decltype(auto) e = sec.flat_elem(i);
        const int end = hi < 0 ? static_cast<int>(e.len()) : hi;
        e.write_substr(static_cast<std::size_t>(lo),
                       static_cast<std::size_t>(end),
                       buf.data() + static_cast<size_t>(i) * elem, elem);
    }
}

// ── Fortran ``//`` applied to ARRAYS: ELEMENTAL concatenation ─────────
//
// ``//`` is elemental (F2018 10.1.5), so when one operand is an array the
// result is an array of that shape and each element is the concatenation of
// the corresponding elements; a SCALAR operand is conformable with any shape
// and contributes its (single) value to every element.  The lowering emits
// ``f2c::concat_arrays(a, b)`` for that case (the scalar case keeps the
// ordinary ``std::string`` ``+``).
//
// The result element is an OWNING dynamic string: the width is the sum of
// the operand widths, which the standard computes per element.  The
// conversion of one operand element to characters goes through
// ``data()``/``size()`` when the type has them — Fortran CHARACTER storage
// is padded and NOT NUL-terminated, so the declared width is the authority
// (the same rule ``fortran_string.h``'s ``_concat_operand`` states for the
// scalar spelling; this header is included before it, so the rule is
// restated here rather than reached backwards).
namespace detail {
template<typename X, typename = void>
struct _cat_chars {
    static std::string get(const X& x) { return std::string(x); }
};
template<typename X>
struct _cat_chars<X, std::void_t<
        decltype(std::declval<const X&>().data()),
        decltype(std::declval<const X&>().size())>> {
    static std::string get(const X& x) {
        return std::string(x.data(), static_cast<std::size_t>(x.size()));
    }
};
template<typename X> struct _cat_rank { static constexpr int value = 0; };
template<typename T, int N> struct _cat_rank<arr<T, N>> {
    static constexpr int value = N;
};

} // namespace detail

// ``fstring_dyn`` is LENGTH-FIXED once constructed (its assignment pads or
// truncates to the current length), so a concatenation result must be sized
// to the value it receives — the width is the operand lengths' sum, a
// run-time fact.
inline void _cat_put(fstring_dyn& d, const std::string& v) {
    d.resize(v.size());
    d = v;
}

// The ARRAY half of that walk, in the rank-1 flat order every array operand
// here shares.  Written against ``to_arr()`` — the runtime's ONE
// materialization hook — rather than against ``arr``: the other array
// families (a native descriptor, a section proxy, a part reference) are
// arrays to Fortran too, and keying on the concrete container left
// ``"?" // a1(1:2) // "?"`` with no candidate at all when ``a1`` was such a
// one (measured: gap_dg_deferred_character_7).
template<typename V>
inline arr<fstring_dyn, 1> _cat_arr_scalar(const V& a,
                                           const std::string& rhs) {
    auto av = a.to_arr();
    arr<fstring_dyn, 1> r(static_cast<int>(av.capacity()));
    for (int i = 0, c = static_cast<int>(av.capacity()); i < c; ++i)
        _cat_put(r.flat_elem(i),
                 detail::_cat_chars<typename decltype(av)::value_type>::get(
                     av.flat_elem(i)) + rhs);
    return r;
}
template<typename V>
inline arr<fstring_dyn, 1> _cat_scalar_arr(const std::string& lhs,
                                           const V& a) {
    auto av = a.to_arr();
    arr<fstring_dyn, 1> r(static_cast<int>(av.capacity()));
    for (int i = 0, c = static_cast<int>(av.capacity()); i < c; ++i)
        _cat_put(r.flat_elem(i),
                 lhs + detail::_cat_chars<
                     typename decltype(av)::value_type>::get(av.flat_elem(i)));
    return r;
}
template<typename A, typename B>
inline arr<fstring_dyn, 1> _cat_arr_arr(const A& a, const B& b) {
    auto av = a.to_arr();
    auto bv = b.to_arr();
    const int na = static_cast<int>(av.capacity());
    const int nb = static_cast<int>(bv.capacity());
    arr<fstring_dyn, 1> r(na);
    using AT = typename decltype(av)::value_type;
    using BT = typename decltype(bv)::value_type;
    for (int i = 0, c = na < nb ? na : nb; i < c; ++i)
        _cat_put(r.flat_elem(i),
                 detail::_cat_chars<AT>::get(av.flat_elem(i))
                 + detail::_cat_chars<BT>::get(bv.flat_elem(i)));
    return r;
}

// ONE dispatcher for every operand pair: the body below already splits the
// three cases by the ``to_arr()`` hook, so a second gate on the concrete
// ``arr`` spelling only ever REMOVED candidates.  It excluded arr×arr — the
// commonest case of all, ``bar(i)//"x"`` over two array values — and every
// other array spelling that is not literally ``arr``.
template<typename A, typename B,
         std::enable_if_t<(_has_to_arr<std::decay_t<A>>::value
                           || _has_to_arr<std::decay_t<B>>::value), int> = 0>
inline auto concat_arrays(const A& a, const B& b) {
    if constexpr (!_has_to_arr<std::decay_t<A>>::value) {
        return _cat_scalar_arr(detail::_cat_chars<A>::get(a), b);
    } else if constexpr (!_has_to_arr<std::decay_t<B>>::value) {
        return _cat_arr_scalar(a, detail::_cat_chars<B>::get(b));
    } else {
        return _cat_arr_arr(a, b);
    }
}


} // namespace f2c
