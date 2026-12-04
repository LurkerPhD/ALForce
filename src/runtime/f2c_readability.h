#pragma once

#ifdef __cplusplus
#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace f2c {

namespace detail {

template <typename T, typename = void>
struct scalar_val_type {
    using type = T;
};

template <typename T>
struct scalar_val_type<T, std::void_t<typename T::value_type>> {
    using type = typename T::value_type;
};

template <typename T>
inline constexpr typename scalar_val_type<T>::type unwrap_val(const T& v) noexcept {
    return static_cast<typename scalar_val_type<T>::type>(v);
}

}  // namespace detail

// Overflow-safe Fortran DO trip count: evaluates start, end, and step once.
template <typename T1, typename T2, typename T3>
inline constexpr std::uint64_t do_trip(const T1& start_raw, const T2& end_raw, const T3& step_raw) noexcept {
    const auto s0 = detail::unwrap_val(start_raw);
    const auto e0 = detail::unwrap_val(end_raw);
    const auto st0 = detail::unwrap_val(step_raw);
    using T = std::common_type_t<decltype(s0), decltype(e0), decltype(st0)>;
    const T start = static_cast<T>(s0);
    const T end = static_cast<T>(e0);
    const T step = static_cast<T>(st0);
    if (step > 0) {
        return end >= start
            ? (static_cast<std::uint64_t>(end) - static_cast<std::uint64_t>(start))
                  / static_cast<std::uint64_t>(step)
                  + 1ULL
            : 0ULL;
    }
    if (step < 0) {
        return start >= end
            ? (static_cast<std::uint64_t>(start) - static_cast<std::uint64_t>(end))
                  / (0ULL - static_cast<std::uint64_t>(step))
                  + 1ULL
            : 0ULL;
    }
    return 0ULL;
}

// Unsigned wraparound step addition matching Fortran DO index progression.
template <typename T1, typename T2>
inline constexpr auto do_add(const T1& v_raw, const T2& step_raw) noexcept {
    const auto v = detail::unwrap_val(v_raw);
    using T = std::remove_const_t<decltype(v)>;
    const T step = static_cast<T>(detail::unwrap_val(step_raw));
    return static_cast<T>(static_cast<std::uint64_t>(v) + static_cast<std::uint64_t>(step));
}

// Clamped [0, 2147483647] array extent helpers.
inline constexpr int clamp_ext(long long hi) noexcept {
    if (hi <= 0LL) return 0;
    return hi >= 2147483647LL ? 2147483647 : static_cast<int>(hi);
}

inline constexpr int clamp_ext(long long lo, long long hi) noexcept {
    const long long diff = hi - lo + 1LL;
    if (diff <= 0LL) return 0;
    return diff >= 2147483647LL ? 2147483647 : static_cast<int>(diff);
}

namespace detail {

template <typename U>
inline char* alias_ptr_impl(U* p, int) noexcept {
    return reinterpret_cast<char*>(const_cast<std::remove_const_t<U>*>(p));
}

template <typename Obj>
inline auto alias_ptr_impl(Obj& obj, int) noexcept
    -> decltype(reinterpret_cast<char*>(const_cast<std::remove_pointer_t<decltype(obj.data())>*>(obj.data()))) {
    return reinterpret_cast<char*>(const_cast<std::remove_pointer_t<decltype(obj.data())>*>(obj.data()));
}

template <typename Obj>
inline char* alias_ptr_impl(Obj& obj, long) noexcept {
    return reinterpret_cast<char*>(const_cast<std::remove_pointer_t<decltype(&obj)>*>(&obj));
}

}  // namespace detail

// Reinterpret a storage-associated base (pointer, buffer, array, or common_ref) as T& at byte_off.
template <typename T, typename Base>
inline T& alias(Base&& base, std::ptrdiff_t byte_off = 0) noexcept {
    return *reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0) + byte_off);
}

}  // namespace f2c

#ifndef F2C_ATTR_COMMON_BA
#if defined(__GNUC__) || defined(__clang__)
#define F2C_ATTR_COMMON_BA __attribute__((common))
#else
#define F2C_ATTR_COMMON_BA
#endif
#endif

#define F2C_COMMON_STORAGE(sym, size) \
    extern "C" { alignas(16) F2C_ATTR_COMMON_BA char sym[size]; }

#define F2C_OPT_REF(T, name, ptr) \
    T _f2c_absent_##name = {}; \
    T& name = ((ptr) ? *static_cast<T*>(ptr) : _f2c_absent_##name)

#ifndef F2C_STRUCT_CTOR_OMITTED_T
#define F2C_STRUCT_CTOR_OMITTED_T
struct _f2c_struct_ctor_omitted_t {};
#endif

#endif
