#pragma once

#ifdef __cplusplus
#include <array>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>

namespace f2c {

#ifdef F2C_ABI_IFORT
namespace detail {
struct ifort_alloc_char_desc {
    void* base_addr = nullptr;
    std::size_t elem_len = 0;
    std::ptrdiff_t reserved0 = 0;
    std::ptrdiff_t flags = 0x80;
    std::ptrdiff_t rank = 0;
    std::ptrdiff_t reserved1 = 0;
};
static_assert(sizeof(ifort_alloc_char_desc) == 48,
              "Intel rank-0 allocatable CHARACTER descriptor must be 48 bytes");
}  // namespace detail
#endif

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

// Invoke a scalar deferred-length ALLOCATABLE CHARACTER Fortran ABI procedure.
template <typename Fn, typename... Args>
inline fstring_dyn call_alloc_char_ret(Fn&& fn, Args&&... args) {
#ifdef F2C_ABI_IFORT
    detail::ifort_alloc_char_desc _desc{};
    std::forward<Fn>(fn)(static_cast<void*>(&_desc), std::forward<Args>(args)...);
    fstring_dyn _res;
    if ((_desc.flags & 1) != 0 && _desc.base_addr != nullptr) {
        if (_desc.elem_len > 0) {
            _res = fstring_dyn(std::string(
                static_cast<const char*>(_desc.base_addr), _desc.elem_len));
        }
        detail::ifort_free_block(_desc.base_addr);
    }
    return _res;
#else
    char* _pstr = nullptr;
    f2c_len_t _slen = 0;
    std::forward<Fn>(fn)(static_cast<void*>(&_pstr), &_slen, std::forward<Args>(args)...);
    fstring_dyn _res;
    if (_pstr != nullptr) {
        if (_slen > 0) {
            _res = fstring_dyn(std::string(_pstr, static_cast<std::size_t>(_slen)));
        }
        std::free(_pstr);
    }
    return _res;
#endif
}

// Callee-side RAII binder transferring a local f2c::fortran_char result to the
// target Fortran compiler's deferred-length ALLOCATABLE CHARACTER result ABI.
class alloc_char_result_scope {
public:
#ifdef F2C_ABI_IFORT
    alloc_char_result_scope(fortran_char& res, void* desc_slot) noexcept
        : res_(res), desc_(static_cast<detail::ifort_alloc_char_desc*>(desc_slot)) {
        if (desc_ != nullptr) {
            if ((desc_->flags & 1) != 0 && desc_->base_addr != nullptr) {
                detail::ifort_free_block(desc_->base_addr);
            }
            desc_->base_addr = nullptr;
            desc_->elem_len = 0;
            desc_->reserved0 = 0;
            desc_->flags = 0x80;
            desc_->rank = 0;
            desc_->reserved1 = 0;
        }
    }

    ~alloc_char_result_scope() noexcept {
        if (desc_ != nullptr && res_.data_ != nullptr) {
            const std::size_t n = res_.len();
            void* mem = detail::ifort_alloc_block(n > 0 ? n : 1);
            if (mem != nullptr) {
                if (n > 0 && res_.data() != nullptr) {
                    std::memcpy(mem, res_.data(), n);
                } else {
                    static_cast<char*>(mem)[0] = ' ';
                }
                desc_->base_addr = mem;
                desc_->elem_len = n;
                desc_->flags = 0x85;
            }
        }
        res_.deallocate();
    }
#else
    alloc_char_result_scope(fortran_char& res, void* pstr_slot, f2c_len_t* plen_slot) noexcept
        : res_(res), pstr_(static_cast<char**>(pstr_slot)), plen_(plen_slot) {
        if (pstr_ != nullptr) *pstr_ = nullptr;
        if (plen_ != nullptr) *plen_ = 0;
    }

    ~alloc_char_result_scope() noexcept {
        if (pstr_ != nullptr && plen_ != nullptr && res_.data_ != nullptr) {
            *pstr_ = res_.data();
            *plen_ = static_cast<f2c_len_t>(res_.len());
            res_.data_ = nullptr;
            res_.len_ = 0;
        } else {
            res_.deallocate();
        }
    }
#endif

    alloc_char_result_scope(const alloc_char_result_scope&) = delete;
    alloc_char_result_scope& operator=(const alloc_char_result_scope&) = delete;
    alloc_char_result_scope(alloc_char_result_scope&&) = delete;
    alloc_char_result_scope& operator=(alloc_char_result_scope&&) = delete;

private:
    fortran_char& res_;
#ifdef F2C_ABI_IFORT
    detail::ifort_alloc_char_desc* desc_;
#else
    char** pstr_;
    f2c_len_t* plen_;
#endif
};

// Invoke an explicit-shape ARRAY-returning Fortran ABI procedure without an IIFE.
template <typename T, int R, typename Fn, typename... Args>
inline array<T, R> call_arr_ret(std::array<int, R> dims, Fn&& fn, Args&&... args) {
    array<T, R> _res(dims);
    fn(result_slot<T, R>(_res).abi_arg(), std::forward<Args>(args)...);
    return _res;
}

// Tag an ALLOCATABLE, INTENT(OUT) actual argument so f2c::abi_call
// deallocates it on entry after all call-site expressions are evaluated.
template <typename T>
struct intent_out_arg {
    T& ref;
};

template <typename T>
inline intent_out_arg<T> intent_out(T& ref) noexcept {
    return {ref};
}

namespace detail {

template <typename T>
struct is_intent_out_arg : std::false_type {};

template <typename T>
struct is_intent_out_arg<intent_out_arg<T>> : std::true_type {};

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
struct is_abi_char_arg<intent_out_arg<T>> : is_abi_char_arg<std::remove_reference_t<T>> {};

template <typename Arg>
inline void prepare_intent_out(Arg&& arg) {
    if constexpr (is_intent_out_arg<std::decay_t<Arg>>::value) {
        arg.ref.deallocate();
    }
}

template <typename T>
inline constexpr bool is_abi_char_arg_v = is_abi_char_arg<std::remove_reference_t<T>>::value;

template <typename Arg>
inline void* to_abi_arg(Arg&& arg) {
    using Raw = std::remove_reference_t<Arg>;
    using Dec = std::decay_t<Arg>;
    if constexpr (is_intent_out_arg<Dec>::value) {
        return to_abi_arg(arg.ref);
    } else if constexpr (std::is_array_v<Raw>) {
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
    if constexpr (is_intent_out_arg<std::decay_t<Arg>>::value) {
        return abi_char_lens(arg.ref);
    } else if constexpr (std::is_array_v<Arg>) {
        constexpr std::size_t N = std::extent_v<Arg>;
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(N > 0 ? N - 1 : 0)};
    } else if constexpr (is_common_ref_fstring<std::decay_t<Arg>>::value) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(arg.len())};
    } else if constexpr (std::is_same_v<std::decay_t<Arg>, char_array_pack>) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(f2c::char_array_elem_len(arg))};
    } else if constexpr (is_abi_char_arg_v<Arg>) {
        return std::tuple<f2c_len_t>{static_cast<f2c_len_t>(f2c::len<f2c_len_t>(arg))};
    } else {
        return std::tuple<>{};
    }
}

template <typename Sig>
struct abi_fn_params;

template <typename Ret, typename... Params>
struct abi_fn_params<Ret(Params...)> {
    using return_type = Ret;
    using tuple_type = std::tuple<Params...>;
    using sret_fn_ptr = void (*)(Ret*, Params...);
};

template <typename Ret, typename... Params>
struct abi_fn_params<Ret(Params...) noexcept> {
    using return_type = Ret;
    using tuple_type = std::tuple<Params...>;
    using sret_fn_ptr = void (*)(Ret*, Params...);
};

template <typename Param, typename Arg>
inline decltype(auto) to_abi_param(Arg&& arg) {
    using DecParam = std::decay_t<Param>;
    if constexpr (std::is_same_v<DecParam, void*> ||
                  std::is_same_v<DecParam, const void*>) {
        return to_abi_arg(std::forward<Arg>(arg));
    } else {
        return std::forward<Arg>(arg);
    }
}

template <typename Fn, std::size_t... Is, typename... Args>
inline decltype(auto) abi_call_impl(Fn&& fn, std::index_sequence<Is...>, Args&&... args) {
    using FnSig = std::remove_pointer_t<std::decay_t<Fn>>;
    using FnInfo = abi_fn_params<FnSig>;
    using Ret = typename FnInfo::return_type;
    if constexpr (is_abi_descriptor<Ret>::value) {
        // gfortran's ABI for allocatable-array function results passes a
        // hidden first descriptor pointer (sret) and requires ret.data == NULL
        // on entry (otherwise gfortran calls free() on uninitialized stack
        // garbage). Zero-initializing Ret here satisfies both gfortran and
        // C++ callees.
        (prepare_intent_out(args), ...);
        Ret ret{};
        using SretFn = typename FnInfo::sret_fn_ptr;
        auto raw_fn = reinterpret_cast<void (*)()>(+fn);
        auto sret_fn = reinterpret_cast<SretFn>(raw_fn);
        if constexpr (sizeof...(Args) == 0) {
            sret_fn(&ret);
        } else if constexpr (!(is_abi_char_arg_v<Args> || ...)) {
            using Params = typename FnInfo::tuple_type;
            sret_fn(&ret, to_abi_param<std::tuple_element_t<Is, Params>>(
                              std::forward<Args>(args))...);
        } else {
            using Params = typename FnInfo::tuple_type;
            auto lens = std::tuple_cat(abi_char_lens(args)...);
            std::apply(
                sret_fn,
                std::tuple_cat(
                    std::forward_as_tuple(
                        &ret,
                        to_abi_param<std::tuple_element_t<Is, Params>>(
                            std::forward<Args>(args))...),
                    std::move(lens)));
        }
        return ret;
    } else if constexpr (sizeof...(Args) == 0) {
        return std::forward<Fn>(fn)();
    } else {
        (prepare_intent_out(args), ...);
        using Params = typename FnInfo::tuple_type;
        if constexpr (!(is_abi_char_arg_v<Args> || ...)) {
            return std::forward<Fn>(fn)(
                to_abi_param<std::tuple_element_t<Is, Params>>(
                    std::forward<Args>(args))...);
        } else {
            auto lens = std::tuple_cat(abi_char_lens(args)...);
            return std::apply(
                std::forward<Fn>(fn),
                std::tuple_cat(
                    std::forward_as_tuple(
                        to_abi_param<std::tuple_element_t<Is, Params>>(
                            std::forward<Args>(args))...),
                    std::move(lens)));
        }
    }
}

}  // namespace detail

// Forward a Fortran ABI call without call-site f2c_arg(...) or trailing char lengths.
template <typename Fn, typename... Args>
inline decltype(auto) abi_call(Fn&& fn, Args&&... args) {
    return detail::abi_call_impl(
        std::forward<Fn>(fn),
        std::index_sequence_for<Args...>{},
        std::forward<Args>(args)...);
}

}  // namespace f2c
#endif
