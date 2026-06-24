// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — DATA statement initialization helper
//
// Fortran DATA: compile-time initialization, executed once before
// any executable statements. Variables retain values across calls.
//
// Usage in generated C++:
//   static f2c::data_var<f2c_integer> num = 7;  // DATA num /7/
//   write(6, *) num;   // uses implicit conversion
//   num = num + 1;     // regular assignment
//
// Multi-value array initialization:
//   static f2c::data_arr<f2c_integer, 3> arr = {1, 2, 3};
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <utility>

namespace f2c {

// ── Single-value DATA variable ─────────────────────────────────

template<typename T>
struct data_var {
    using value_type = T;
    T val;

    // Construction from value
    data_var() : val{} {}
    data_var(T v) : val(v) {}
    // Template constructor accepts any type convertible to T
    // (needed when T is f2c_logical (struct) and value is int)
    template<typename U, typename = std::enable_if_t<!std::is_same_v<std::decay_t<U>, data_var> && std::is_constructible_v<T, U>>>
    data_var(U&& v) : val(std::forward<U>(v)) {}
    data_var& operator=(T v) { val = v; return *this; }

    // Implicit conversion for read access
    operator T&() { return val; }
    operator const T&() const { return val; }
    // bool conversion for use in if/while conditions (T = f2c_logical)
    explicit operator bool() const { return static_cast<bool>(val); }

    // Assignment through the wrapper
    template<typename U, typename = std::enable_if_t<std::is_convertible_v<U, T>>>
    T& operator=(U&& v) { val = std::forward<U>(v); return val; }

    // Arithmetic operators
    T& operator+=(const T& v) { val += v; return *this; }
    T& operator-=(const T& v) { val -= v; return *this; }
    T& operator*=(const T& v) { val *= v; return *this; }
    T& operator/=(const T& v) { val /= v; return *this; }

    // Address-of for passing to functions
    T* operator&() { return &val; }
    const T* operator&() const { return &val; }

    // Comparison
    bool operator==(const T& v) const { return val == v; }
    bool operator!=(const T& v) const { return val != v; }
    bool operator<(const T& v) const { return val < v; }
    bool operator<=(const T& v) const { return val <= v; }
    bool operator>(const T& v) const { return val > v; }
    bool operator>=(const T& v) const { return val >= v; }
};

// ── Logical operators for data_var<f2c_logical> ──────────────────
// f2c_logical's friend operators take f2c_logical by value. When
// data_var<f2c_logical> is used with || or &&, the implicit conversion
// via operator T&() followed by explicit operator bool() creates
// ambiguity with built-in operator||(bool, bool). These overloads
// resolve by taking data_var directly and converting via const T&.

template<typename T>
inline f2c_logical operator||(const data_var<T>& a, const data_var<T>& b) {
    const T& av = a; const T& bv = b;
    return av || bv;
}

template<typename T>
inline f2c_logical operator&&(const data_var<T>& a, const data_var<T>& b) {
    const T& av = a; const T& bv = b;
    return av && bv;
}

// ── Array DATA initialization ──────────────────────────────────

template<typename T, std::size_t N>
struct data_arr {
    T val[N];

    // Array access
    T& operator[](std::size_t i) { return val[i]; }
    const T& operator[](std::size_t i) const { return val[i]; }

    // Pointer decay (for I/O: sizeof(arr) etc.)
    operator T*() { return val; }
    operator const T*() const { return val; }
};

// ── Trait to detect data_var<T> at compile time ──────────────────

template<typename T> struct is_data_var : std::false_type {};
template<typename T> struct is_data_var<data_var<T>> : std::true_type {};

} // namespace f2c
