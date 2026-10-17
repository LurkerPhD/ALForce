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
#include <algorithm>
#include <cstdio>
#include <cctype>
#include <ctime>
#include <chrono>

namespace f2c {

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
                          size_t& lo, size_t& hi) {
    auto it = il.begin();
    if (il.size() == 0) { lo = 1; hi = 0; return; }          // s() → empty
    lo = (size_t)(it[0] < 1 ? 1 : it[0]);
    int h = (il.size() >= 2) ? it[1] : it[0];
    // 0 and any negative value are REAL bounds: s(1:0) and s(1:-1) are
    // empty, not "to the end" — the cap clamp below must not revive them.
    hi = (h < 0) ? 0 : (size_t)h;
    if (hi > cap) hi = cap;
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
// The COMMON-block binding wrapper (defined in common.h, which includes this
// header).  A CHARACTER member of a COMMON block is bound as
// ``common_ref<fstring<M>>``, and assigning one to a differently-sized
// fstring — ``save(ii) = spill``, long into short, which Fortran truncates —
// needs an assignment operator on fstring.  It cannot be DEFINED here
// (common_ref is completed only after this header), so it is declared here
// and defined in common.h; a forward declaration is enough to name it.
template<typename T> struct common_ref;

template<typename S>
class substr_proxy {
public:
    using owner = std::remove_const_t<S>;
    substr_proxy(S& o, size_t lo, size_t hi) : _o(&o), _lo(lo), _hi(hi) {}
    // A proxy from an array element's `arr(i)` is built the same way.

    size_t size() const { return _hi >= _lo ? _hi - _lo + 1 : 0; }
    size_t len() const { return size(); }
    const char* data() const { return _o->data() + (_lo ? _lo - 1 : 0); }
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

    constexpr fstring(const char* s) : data_{} {
        for (size_t i = 0; i < N; ++i) data_[i] = ' ';
        if (s) {
            size_t len = 0;
            while (s[len]) ++len;
            size_t copy = len < N ? len : N;
            for (size_t i = 0; i < copy; ++i) data_[i] = s[i];
        }
    }

    fstring(const std::string& s) {
        std::memset(data_, ' ', N);
        size_t copy = s.size() < N ? s.size() : N;
        std::memcpy(data_, s.data(), copy);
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
    fstring_view(char* data, size_t len) : data_(data), len_(len) {}
    fstring_view(const char* data, size_t len) : data_(const_cast<char*>(data)), len_(len) {}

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
    substr_proxy<fstring_view> operator()(std::initializer_list<int> il) {
        size_t lo, hi; substr_bounds(il, len_, lo, hi);
        return substr_proxy<fstring_view>(*this, lo, hi);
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
        std::memcpy(data_, s, copy);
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

    // write_substr(lo, hi, "literal", len) — char literal
    void write_substr(size_t lo, size_t hi, const char* s, size_t n) {
        if (lo < 1) lo = 1;
        if (hi > len_) hi = len_;
        if (lo > hi) return;
        size_t start = lo - 1;
        size_t count = hi - lo + 1;
        size_t copy = n < count ? n : count;
        std::memcpy(data_ + start, s, copy);
        // If source is shorter than range, remaining positions are space-padded
        if (copy < count) {
            std::memset(data_ + start + copy, ' ', count - copy);
        }
    }

    // write_substr(lo, hi, char) — single char
    void write_substr(size_t lo, size_t hi, char c) {
        if (lo < 1) lo = 1;
        if (hi > len_) hi = len_;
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

private:
    char* data_;
    size_t len_;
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
template<typename S> struct is_fstring_like<substr_proxy<S>> : std::true_type {};
template<typename T>
inline constexpr bool is_fstring_like_v = is_fstring_like<T>::value;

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
    // ``f2c::fstrs_view m(buf, len, {2, 4})``.
    fstrs_view(char* p, size_t elem, std::initializer_list<ptrdiff_t> dims)
        : fstrs_view(p, elem, dims.begin(), static_cast<int>(dims.size())) {}
    // The same, for a shape only known at run time — a descriptor's dim
    // entries (``as_char_array`` below) cannot be spelled as a braced list.
    fstrs_view(char* p, size_t elem, const ptrdiff_t* dims, int ndim)
        : _p(p), _elem(elem), _ndim(0), _desc(nullptr), _ops(nullptr) {
        _set_dims(dims, ndim);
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
    size_t count() const {
        if (_ops) return _ops->count(_desc);
        size_t n = 1;
        for (int k = 0; k < _ndim; ++k) n *= static_cast<size_t>(_dims[k]);
        return n;
    }

    // The Fortran element JCARD(i) — 1-based, mutable, so ``jcard(i) = word``
    // and ``jcard(i)(1:6)`` both work through the returned view.  The
    // iteration order is Fortran's: the FIRST subscript varies fastest, so
    // the element offset is the column-major one the declaring side used.
    fstring_view operator()(int i) const {
        return fstring_view(data() + static_cast<size_t>(i - 1) * size(),
                            size());
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2), int> = 0>
    fstring_view operator()(I... idx) const {
        ptrdiff_t is[] = {static_cast<ptrdiff_t>(idx)...};
        constexpr int n = static_cast<int>(sizeof...(I));
        size_t off = 0;
        for (int d = n - 1; d >= 0; --d) {
            off = off * extent(d) + static_cast<size_t>(is[d] - 1);
        }
        return fstring_view(data() + off * size(), size());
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
        char* _start;
        size_t _elem;
        int _count;
        section(char* start, size_t elem, int count)
            : _start(start), _elem(elem), _count(count > 0 ? count : 0) {}
        int size() const { return _count; }

        // Every element gets the same CHARACTER, space-padded to the element
        // length — Fortran's scalar broadcast over a CHARACTER array.
        section& operator=(const char* s) {
            for (int i = 0; i < _count; ++i) {
                fstring_view(_start + static_cast<size_t>(i) * _elem, _elem) = s;
            }
            return *this;
        }
        section& operator=(char c) {
            for (int i = 0; i < _count; ++i) {
                fstring_view(_start + static_cast<size_t>(i) * _elem, _elem) = c;
            }
            return *this;
        }
        section& operator=(const std::string& s) {
            for (int i = 0; i < _count; ++i) {
                fstring_view(_start + static_cast<size_t>(i) * _elem, _elem) = s;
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
                fstring_view(_start + static_cast<size_t>(i) * _elem, _elem) = s;
            }
            return *this;
        }
    };

    section operator()(std::initializer_list<int> il) const {
        int lo = 1, hi = 0;
        auto it = il.begin();
        if (it != il.end()) lo = *it++;
        if (it != il.end()) hi = *it;
        else hi = lo;
        return section(data() + static_cast<size_t>(lo - 1) * size(), size(),
                       hi - lo + 1);
    }

    // ── Whole-array surface ──
    // Forwarded to the fstring_view over the SAME (buffer, element-length)
    // pair, which is byte-identical to the binding this type replaces: the
    // generated call sites already treat these dummies as one CHARACTER
    // ending at the buffer's end (``f2c_arg`` reads ``.data()``; the hidden
    // length argument is the element length).
    operator fstring_view() const { return fstring_view(data(), size()); }
    template<typename X>
    fstrs_view& operator=(const X& x) { fstring_view(*this) = x; return *this; }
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
    // ``IF (ALLOCATED(v)) DEALLOCATE(v)`` idiom is safe.
    void deallocate() {
        if (_ops) _ops->dealloc(_desc);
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
    // The owning face: the caller's descriptor and its operation table, or
    // null/null for a view over storage this object does not own.
    void* _desc;
    const fstrs_owner_ops* _ops;
};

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
                                size_t elem) {
    ptrdiff_t extents[Rank > 0 ? Rank : 1];
    for (int k = 0; k < Rank; ++k) extents[k] = static_cast<ptrdiff_t>(d.extent(k));
    d.set_elem_len(elem);
    // The buffer is the descriptor's own base pointer — not ``d.base()[0]``,
    // whose element type carries no width and whose expression is not even
    // well-formed for a wider element.
    return fstrs_view(reinterpret_cast<char*>(d.base()), elem, extents, Rank);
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
// by ``as_char_array`` (``set_elem_len``), before the view can be resized, so
// the ALLOCATE that the callee performs sizes its block off the lengths the
// caller's array really has.
template <int Rank>
inline fstrs_view as_alloc_char_array(fortran_array<fstring<0>, Rank>& d,
                                      size_t elem) {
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
}  // namespace detail

template <typename Src>
inline fstring<0>* char_array_elems(const Src& src) {
    if constexpr (detail::has_data_member<Src>::value) {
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

    explicit fstring_dyn(size_t n) { resize(n); }

    // ALLOCATE(CHARACTER(LEN=n) :: var) — set the declared length.  The
    // content is undefined after ALLOCATE; space-fill so LEN_TRIM()/TRIM()
    // behave like an empty string (Fortran's space-padding convention).
    void resize(size_t n) { data_.assign(n, ' '); }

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
        if (copy > 0) std::memcpy(&data_[0], s, copy);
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

    // ── Substring assignment: s(lo:hi) = src ──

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
inline size_t char_array_elem_len(const fstrs_view& s) { return s.len(); }

template <size_t N>
inline size_t char_array_elem_len(const fstring<N>&) { return N; }

inline size_t char_array_elem_len(const fstring_dyn& s) { return s.len(); }

// A CHARACTER array whose elements have a DEFERRED length crosses as its own
// descriptor; the element length is the size the ALLOCATE recorded in it.
template <size_t N, int Rank>
inline size_t char_array_elem_len(const fortran_array<fstring<N>, Rank>& d) {
    return static_cast<size_t>(d.elem_len_bytes());
}

template <int Rank>
inline size_t char_array_elem_len(const fortran_array<fstring_dyn, Rank>& d) {
    return static_cast<size_t>(d.elem_len_bytes());
}

// The element length of an element TYPE, without an element to read it from
// — the answer for a ZERO-SIZE array, whose storage has no element 0 to
// consult.  A fixed-length element states it in its type (``fstring<N>``);
// a deferred one cannot (its length is a runtime fact the empty array's
// storage does not carry), and 0 is the honest answer there.
template <size_t N>
inline size_t char_array_elem_len_of_type(const fstring<N>*) { return N; }
inline size_t char_array_elem_len_of_type(const fstring_dyn*) { return 0; }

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
    char* p = data();
    arr<fstring_dyn, 1> r(std::array<int, 1>{n});
    r.resize_each(elem);
    fstring_dyn* dst = r.data();
    for (int i = 0; i < n; ++i)
        dst[i] = fstring_view(p + static_cast<size_t>(i) * elem, elem);
    return r;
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
    void deallocate() {
        if (data_) std::free(data_);
        data_ = nullptr;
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
        if (len_ != n || !data_) resize(n);
        if (n > 0 && data_) std::memcpy(data_, s, n);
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
        if (this != &rhs) assign(rhs.data(), rhs.len_);
        return *this;
    }

    // ── Substring assignment: s(lo:hi) = src ──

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
// substring or intrinsic result (``std::string``).  A NUL-terminated
// literal/C string passes its own ``strlen``.
inline size_t _slen(const char* s) { return s ? std::strlen(s) : 0; }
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
// A ``const char*`` set already has its own pointer form; nothing to add.
// A SUBSTRING is a CHARACTER object of its own width — the proxy iterates the
// owner's storage, but the extent it denotes is its own, so a length read
// through this pair answers the window and not the owner.
template<typename S> inline size_t _slen(const substr_proxy<S>& s) {
    return s.size();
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

// Two CHARACTER operands.  The set is taken TRIMMED; the string keeps its own
// extent, so a set is never given the string's length and vice versa.
template<typename S, typename T>
f2c_i4 scan(const S& s, const T& set, bool back = false) {
    return _scan_n(_sptr(s), _slen(s), _sptr(set), _slen(set), back);
}

// A single char as the set is a length-1 set — the shape ``SCAN(s,
// ACHAR(9))`` lowers to (ACHAR is a bare ``static_cast<char>``).  More
// specialized than the two-operand template above, so it wins for a char set.
template<typename S>
f2c_i4 scan(const S& s, char c, bool back = false) {
    return _scan_n(_sptr(s), _slen(s), &c, 1, back);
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

inline fstring<1> fchar(f2c_i4 i) {
    fstring<1> result;
    result(1) = static_cast<char>(i);
    return result;
}

// Overload returning plain char for CHARACTER*1
inline char char_to_char(f2c_i4 i) {
    return static_cast<char>(i);
}

// ── LGE / LGT / LLE / LLT (ASCII lexical comparison) ──

template<size_t N, size_t M>
bool lge(const fstring<N>& a, const fstring<M>& b) {
    size_t min_n = N < M ? N : M;
    int cmp = std::strncmp(a.data(), b.data(), min_n);
    if (cmp != 0) return cmp > 0;
    return N >= M;
}

template<size_t N, size_t M>
bool lgt(const fstring<N>& a, const fstring<M>& b) {
    size_t min_n = N < M ? N : M;
    int cmp = std::strncmp(a.data(), b.data(), min_n);
    if (cmp != 0) return cmp > 0;
    return N > M;
}

template<size_t N, size_t M>
bool lle(const fstring<N>& a, const fstring<M>& b) {
    return !lgt(a, b);
}

template<size_t N, size_t M>
bool llt(const fstring<N>& a, const fstring<M>& b) {
    return !lge(a, b);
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
// Gets an environment variable value into a Fortran fstring.
template<size_t N>
inline void getenv(const char* name, f2c::fstring<N>& value) {
    const char* env_val = std::getenv(name);
    if (env_val) {
        size_t len = std::strlen(env_val);
        size_t copy = len < N ? len : N;
        std::memset(value.data(), ' ', N);
        std::memcpy(value.data(), env_val, copy);
    } else {
        std::memset(value.data(), ' ', N);
    }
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

// ── SYSTEM — Fortran SYSTEM intrinsic ────────────────────────────
// Executes a shell command and returns the exit status.
// Converts the fstring command to a null-terminated C string for std::system().
template<size_t N>
inline f2c_i4 system(f2c::fstring<N>& cmd) {
    std::string cmd_str = cmd.to_string();
    return static_cast<f2c_i4>(std::system(cmd_str.c_str()));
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

// ── Fortran DATE/TIME intrinsic subroutines (fstring overloads) ──
template<std::size_t N>
inline void date(fstring<N>& d) {
    std::time_t now = std::time(nullptr);
    std::tm* tm = std::localtime(&now);
    char buf[16];
    std::strftime(buf, sizeof(buf), "%Y%m%d", tm);
    d = buf;
}
template<std::size_t N>
inline void time(fstring<N>& t) {
    std::time_t now = std::time(nullptr);
    std::tm* tm_info = std::localtime(&now);
    char buf[16];
    std::strftime(buf, sizeof(buf), "%H:%M:%S", tm_info);
    t = buf;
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
inline constexpr bool _is_strish_v = _is_strish<std::decay_t<X>>::value;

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
    if constexpr (_is_substr_proxy_v<X>) {
        return x.str();
    } else if constexpr (_has_data_and_size<std::decay_t<X>>::value) {
        return std::string(x.data(), x.size());
    } else {
        return std::string(x);
    }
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
inline std::string merge(const char* tsource, const char* fsource,
                         f2c_l4 mask) {
    return mask ? std::string(tsource) : std::string(fsource);
}

// ``fortran_char`` IS an ABI descriptor: its whole value is the object the
// native Fortran side defines for a deferred-length ALLOCATABLE CHARACTER
// (common.h's ``is_abi_descriptor`` explains why that must cross the ABI by
// address rather than by its data field).
template <>
struct is_abi_descriptor<fortran_char> : std::true_type {};

} // namespace f2c
