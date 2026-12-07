#pragma once

#ifdef __cplusplus
#include <array>
#include <cstddef>
#include <tuple>
#include <type_traits>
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

namespace detail {

template <typename T>
struct is_abi_char : std::false_type {};

template <std::size_t N>
struct is_abi_char<fstring<N>> : std::true_type {};

template <>
struct is_abi_char<fstring_view> : std::true_type {};

template <>
struct is_abi_char<fstring_dyn> : std::true_type {};

template <>
struct is_abi_char<fortran_char> : std::true_type {};

template <>
struct is_abi_char<fstrs_view> : std::true_type {};

template <>
struct is_abi_char<char_array_pack> : std::true_type {};

template <std::size_t N>
struct is_abi_char<common_ref<fstring<N>>> : std::true_type {};

template <typename T>
struct is_common_ref_fstring : std::false_type {};

template <std::size_t N>
struct is_common_ref_fstring<common_ref<fstring<N>>> : std::true_type {};

template <typename T, int Rank>
struct is_abi_char<fortran_array<T, Rank>> : is_abi_char<std::decay_t<T>> {};

template <typename T>
struct is_fortran_array_type : std::false_type {};

template <typename T, int Rank>
struct is_fortran_array_type<fortran_array<T, Rank>> : std::true_type {};

template <typename T, typename = void>
struct is_abi_char_container : std::false_type {};

template <typename T>
struct is_abi_char_container<
    T,
    std::void_t<typename T::value_type, decltype(std::declval<const T&>().data())>>
    : is_abi_char<std::decay_t<typename T::value_type>> {};

template <typename T>
struct is_abi_char_arg
    : std::bool_constant<
          is_abi_char<std::decay_t<T>>::value ||
          is_abi_char_container<std::decay_t<T>>::value> {};

template <std::size_t N>
struct is_abi_char_arg<const char[N]> : std::true_type {};

template <std::size_t N>
struct is_abi_char_arg<char[N]> : std::true_type {};

template <typename T>
inline constexpr bool is_abi_char_arg_v = is_abi_char_arg<std::remove_reference_t<T>>::value;

template <typename Arg>
inline void* to_abi_arg(Arg&& arg) {
    using Raw = std::remove_reference_t<Arg>;
    using Dec = std::decay_t<Arg>;
    if constexpr (std::is_array_v<Raw>) {
        return f2c_arg(arg);
    } else if constexpr (std::is_null_pointer_v<Dec>) {
        return static_cast<void*>(nullptr);
    } else if constexpr (std::is_pointer_v<Dec>) {
        return const_cast<void*>(static_cast<const void*>(arg));
    } else {
        return f2c_arg(arg);
    }
}

template <typename Arg>
inline auto abi_char_lens(const Arg& arg) {
    if constexpr (std::is_array_v<Arg>) {
        constexpr std::size_t N = std::extent_v<Arg>;
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(N > 0 ? N - 1 : 0)};
    } else if constexpr (is_common_ref_fstring<std::decay_t<Arg>>::value) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(arg.len())};
    } else if constexpr (std::is_same_v<std::decay_t<Arg>, char_array_pack>) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(f2c::char_array_elem_len(arg))};
    } else if constexpr (is_fortran_array_type<std::decay_t<Arg>>::value && is_abi_char_arg_v<Arg>) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(arg.elem_len_bytes())};
    } else if constexpr (is_abi_char_arg_v<Arg>) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(f2c::len<f2c_len_t>(arg))};
    } else {
        return std::tuple<>{};
    }
}

}  // namespace detail

// Forward a Fortran ABI call without call-site f2c_arg(...) or trailing char lengths.
template <typename Fn, typename... Args>
inline decltype(auto) abi_call(Fn&& fn, Args&&... args) {
    if constexpr (!(detail::is_abi_char_arg_v<Args> || ...)) {
        return fn(detail::to_abi_arg(args)...);
    } else {
        return std::apply(
            std::forward<Fn>(fn),
            std::tuple_cat(
                std::make_tuple(detail::to_abi_arg(args)...),
                detail::abi_char_lens(args)...));
    }
}

}  // namespace f2c
#endif
