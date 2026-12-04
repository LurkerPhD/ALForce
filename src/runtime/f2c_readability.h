#pragma once

#ifdef __cplusplus
#include <cstdint>

namespace f2c {

// Overflow-safe Fortran DO trip count: evaluates start, end, and step once.
template <typename T>
inline constexpr std::uint64_t do_trip(T start, T end, T step) noexcept {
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
template <typename T>
inline constexpr T do_add(T v, T step) noexcept {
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

#endif
