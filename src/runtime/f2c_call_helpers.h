#pragma once

#ifdef __cplusplus
#include <array>
#include <cstddef>
#include <utility>

namespace f2c {

// Invoke a fixed-length CHARACTER-returning Fortran ABI procedure without an IIFE.
template <int N, typename Fn, typename... Args>
inline fstring<N> call_char_ret(Fn&& fn, Args&&... args) {
    fstring<N> _res;
    fn(static_cast<void*>(_res.data()), static_cast<f2c_len_t>(N),
       std::forward<Args>(args)...);
    return _res;
}

// Invoke a dynamic-length CHARACTER-returning Fortran ABI procedure without an IIFE.
template <typename Fn, typename... Args>
inline fstring_dyn call_char_ret(f2c_len_t len, Fn&& fn, Args&&... args) {
    fstring_dyn _res = retbuf(static_cast<std::size_t>(len > 0 ? len : 0));
    fn(static_cast<void*>(_res.data()), static_cast<f2c_len_t>(_res.len()),
       std::forward<Args>(args)...);
    return _res;
}

// Invoke an explicit-shape ARRAY-returning Fortran ABI procedure without an IIFE.
template <typename T, int R, typename Fn, typename... Args>
inline array<T, R> call_arr_ret(std::array<int, R> dims, Fn&& fn, Args&&... args) {
    array<T, R> _res(dims);
    fn(result_slot<T, R>(_res).abi_arg(), std::forward<Args>(args)...);
    return _res;
}

}  // namespace f2c
#endif
