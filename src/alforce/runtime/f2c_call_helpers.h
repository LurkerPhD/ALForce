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

#include "f2c_scalar_alloc.h"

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

inline bool ifort_char_desc_is_active(const ifort_alloc_char_desc& d) noexcept {
    return (d.flags & 1) != 0 && d.base_addr != nullptr;
}

inline void ifort_char_desc_reset(ifort_alloc_char_desc& d, std::ptrdiff_t flags = 0x80) noexcept {
    d.base_addr = nullptr;
    d.elem_len = 0;
    d.reserved0 = 0;
    d.flags = flags;
    d.rank = 0;
    d.reserved1 = 0;
}

inline void ifort_char_desc_free_and_reset(ifort_alloc_char_desc& d,
                                           bool require_active = true) noexcept {
    if (require_active ? ifort_char_desc_is_active(d) : d.base_addr != nullptr) {
        ifort_free_block(d.base_addr);
    }
    ifort_char_desc_reset(d, 0x80);
}

inline void ifort_char_desc_store_alloc(ifort_alloc_char_desc& d, const char* src,
                                        std::size_t n, bool blank_empty = false) noexcept {
    void* mem = ifort_alloc_block(n > 0 ? n : 1);
    if (mem != nullptr) {
        if (n > 0 && src != nullptr) {
            std::memcpy(mem, src, n);
        } else if (blank_empty) {
            static_cast<char*>(mem)[0] = ' ';
        }
        d.base_addr = mem;
        d.elem_len = n;
        d.flags = 0x85;
    } else {
        ifort_char_desc_reset(d, 0x80);
    }
}

inline void ifort_char_desc_store_ptr(ifort_alloc_char_desc& d, const char* ptr,
                                      std::size_t n) noexcept {
    if (ptr != nullptr) {
        d.base_addr = const_cast<char*>(ptr);
        d.elem_len = n;
        d.flags = 0x3;
    } else {
        d.base_addr = nullptr;
        d.elem_len = 0;
        d.flags = 0;
    }
}

inline fstring_view ifort_char_desc_read_view(const ifort_alloc_char_desc& d) noexcept {
    if (ifort_char_desc_is_active(d)) {
        return fstring_view(static_cast<const char*>(d.base_addr), d.elem_len);
    }
    return fstring_view(static_cast<const char*>(nullptr), 0);
}
}  // namespace detail
#else
namespace detail {
struct gfortran_char_slot_snapshot {
    char* orig_pstr = nullptr;
    f2c_len_t orig_slen = 0;

    void capture(char* p, f2c_len_t n) noexcept {
        orig_pstr = p;
        orig_slen = n;
    }

    void commit_slot_if_changed(char* cur_p, std::size_t cur_n,
                                char** out_pstr, f2c_len_t* out_plen) const noexcept {
        if (out_pstr == nullptr || out_plen == nullptr) return;
        const f2c_len_t cur_slen = cur_p != nullptr ? static_cast<f2c_len_t>(cur_n) : 0;
        if (cur_p != orig_pstr || cur_slen != orig_slen) {
            *out_pstr = cur_p;
            *out_plen = cur_slen;
        }
    }

    void commit_alloc_if_changed(char* cur_p, f2c_len_t cur_n,
                                 fortran_char* actual) const noexcept {
        if (actual == nullptr) return;
        const f2c_len_t cur_slen = cur_p != nullptr ? cur_n : 0;
        if (cur_p != orig_pstr || cur_slen != orig_slen) {
            actual->data_ = cur_p;
            actual->len_ = static_cast<std::size_t>(cur_slen);
        }
    }

    void commit_view_if_changed(char* cur_p, f2c_len_t cur_n,
                                fstring_view* ptr_actual) const noexcept {
        if (ptr_actual == nullptr) return;
        const f2c_len_t cur_slen = cur_p != nullptr ? cur_n : 0;
        if (cur_p != orig_pstr || cur_slen != orig_slen) {
            if (cur_p != nullptr) {
                ptr_actual->bind_to(fstring_view(cur_p, cur_slen));
            } else {
                *ptr_actual = nullptr;
            }
        }
    }
};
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
    if (detail::ifort_char_desc_is_active(_desc)) {
        if (_desc.elem_len > 0) {
            const fstring_view v = detail::ifort_char_desc_read_view(_desc);
            _res = fstring_dyn(std::string(v.data(), v.len()));
        }
        detail::ifort_char_desc_free_and_reset(_desc, false);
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
            detail::ifort_char_desc_free_and_reset(*desc_, /*require_active=*/true);
        }
    }

    ~alloc_char_result_scope() noexcept {
        if (desc_ != nullptr && res_.data_ != nullptr) {
            detail::ifort_char_desc_store_alloc(
                *desc_, res_.data(), res_.len(), /*blank_empty=*/true);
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

// Caller-side RAII adapter passing a local deferred-length ALLOCATABLE
// CHARACTER actual to a Fortran ABI dummy argument.
class alloc_char_dummy_arg {
public:
    alloc_char_dummy_arg() noexcept = default;
    explicit alloc_char_dummy_arg(fortran_char& actual) noexcept { bind(actual); }

#ifdef F2C_ABI_IFORT
    void bind(fortran_char& actual) noexcept { bind_impl(&actual, actual); }
    void bind_readonly(const fortran_char& actual) noexcept { bind_impl(nullptr, actual); }
    void bind(fstring_view& actual) noexcept { bind_ptr_impl(&actual, actual); }
    void bind_readonly(const fstring_view& actual) noexcept { bind_ptr_impl(nullptr, actual); }

    ~alloc_char_dummy_arg() noexcept {
        if (is_pointer_) {
            if (ptr_actual_ != nullptr) {
                if (detail::ifort_char_desc_is_active(desc_)) {
                    ptr_actual_->bind_to(detail::ifort_char_desc_read_view(desc_));
                } else {
                    *ptr_actual_ = nullptr;
                }
            }
            return;
        }
        if (detail::ifort_char_desc_is_active(desc_)) {
            if (actual_ != nullptr) {
                const fstring_view v = detail::ifort_char_desc_read_view(desc_);
                actual_->assign(v.len() > 0 ? v.data() : "", v.len());
            }
            detail::ifort_char_desc_free_and_reset(desc_, false);
        } else if (actual_ != nullptr) {
            actual_->deallocate();
            actual_->len_ = 0;
        }
    }

    void* abi_desc() noexcept { return static_cast<void*>(&desc_); }

private:
    void bind_impl(fortran_char* writeback, const fortran_char& actual) noexcept {
        is_pointer_ = false;
        ptr_actual_ = nullptr;
        actual_ = writeback;
        detail::ifort_char_desc_reset(desc_, 0x80);
        if (actual.data_ != nullptr) {
            detail::ifort_char_desc_store_alloc(desc_, actual.data(), actual.len());
        }
    }

    void bind_ptr_impl(fstring_view* writeback, const fstring_view& actual) noexcept {
        is_pointer_ = true;
        actual_ = nullptr;
        ptr_actual_ = writeback;
        detail::ifort_char_desc_reset(desc_, 0);
        detail::ifort_char_desc_store_ptr(desc_, actual.data(), actual.len());
    }

    fortran_char* actual_ = nullptr;
    fstring_view* ptr_actual_ = nullptr;
    bool is_pointer_ = false;
    detail::ifort_alloc_char_desc desc_{};
#else
    // Snapshot the actual without clearing it, and write back only if the
    // callee changed the pointer or length.  This preserves aliased read-only
    // calls (e.g. call sub(s, s)) whether INTENT(IN) is written or omitted.
    void bind(fortran_char& actual) noexcept {
        actual_ = &actual;
        ptr_actual_ = nullptr;
        pstr_ = static_cast<char*>(actual.data_);
        slen_ = static_cast<f2c_len_t>(actual.len_);
        snap_.capture(pstr_, slen_);
    }

    // Borrow an INTENT(IN) actual without clearing its state or writing back,
    // so repeated read-only bindings to the same actual (e.g. call sub(s, s))
    // all observe the original allocation status and length.
    void bind_readonly(const fortran_char& actual) noexcept {
        actual_ = nullptr;
        ptr_actual_ = nullptr;
        pstr_ = static_cast<char*>(actual.data_);
        slen_ = static_cast<f2c_len_t>(actual.len_);
        snap_.capture(pstr_, slen_);
    }

    void bind(fstring_view& actual) noexcept {
        actual_ = nullptr;
        ptr_actual_ = &actual;
        pstr_ = const_cast<char*>(actual.data());
        slen_ = static_cast<f2c_len_t>(actual.len());
        snap_.capture(pstr_, slen_);
    }

    void bind_readonly(const fstring_view& actual) noexcept {
        actual_ = nullptr;
        ptr_actual_ = nullptr;
        pstr_ = const_cast<char*>(actual.data());
        slen_ = static_cast<f2c_len_t>(actual.len());
        snap_.capture(pstr_, slen_);
    }

    ~alloc_char_dummy_arg() noexcept {
        if (ptr_actual_ != nullptr) {
            snap_.commit_view_if_changed(pstr_, slen_, ptr_actual_);
            return;
        }
        snap_.commit_alloc_if_changed(pstr_, slen_, actual_);
    }

    void* abi_pstr() noexcept { return static_cast<void*>(&pstr_); }
    f2c_len_t* abi_plen() noexcept { return &slen_; }

private:
    fortran_char* actual_ = nullptr;
    fstring_view* ptr_actual_ = nullptr;
    detail::gfortran_char_slot_snapshot snap_{};
    char* pstr_ = nullptr;
    f2c_len_t slen_ = 0;
#endif

    alloc_char_dummy_arg(const alloc_char_dummy_arg&) = delete;
    alloc_char_dummy_arg& operator=(const alloc_char_dummy_arg&) = delete;
    alloc_char_dummy_arg(alloc_char_dummy_arg&&) = delete;
    alloc_char_dummy_arg& operator=(alloc_char_dummy_arg&&) = delete;
};

// Callee-side RAII scope binding a deferred-length ALLOCATABLE CHARACTER
// dummy argument's Fortran ABI slot to a local fortran_char object.
class alloc_char_dummy_scope {
public:
#ifdef F2C_ABI_IFORT
    alloc_char_dummy_scope(void* desc_slot, bool intent_out, bool intent_in = false) noexcept
        : desc_(intent_in ? nullptr : static_cast<detail::ifort_alloc_char_desc*>(desc_slot)) {
        auto* src = static_cast<detail::ifort_alloc_char_desc*>(desc_slot);
        if (src != nullptr && detail::ifort_char_desc_is_active(*src)) {
            if (intent_out && !intent_in) {
                detail::ifort_char_desc_free_and_reset(*src, /*require_active=*/true);
            } else {
                const fstring_view v = detail::ifort_char_desc_read_view(*src);
                res_.resize(v.len());
                if (v.len() > 0 && res_.data() != nullptr)
                    std::memcpy(res_.data(), v.data(), v.len());
            }
        }
    }

    ~alloc_char_dummy_scope() noexcept {
        if (desc_ == nullptr) {
            res_.deallocate();
            return;
        }
        detail::ifort_char_desc_free_and_reset(*desc_, /*require_active=*/false);
        if (res_.data_ != nullptr) {
            detail::ifort_char_desc_store_alloc(*desc_, res_.data(), res_.len());
            res_.deallocate();
        }
    }

    fortran_char& ref() noexcept { return res_; }

private:
    fortran_char res_;
    detail::ifort_alloc_char_desc* desc_;
#else
    // Snapshot the slot without clearing it, and write back only when the
    // callee changes the pointer or length (and never when intent_in is true).
    // This preserves aliased read-only bindings (e.g. call see(s, s)) whether
    // INTENT(IN) is written or omitted.
    alloc_char_dummy_scope(void* pstr_slot, f2c_len_t* plen_slot, bool, bool intent_in = false) noexcept
        : pstr_slot_(intent_in ? nullptr : static_cast<char**>(pstr_slot)),
          plen_slot_(intent_in ? nullptr : plen_slot),
          read_only_(intent_in) {
        auto* pstr = static_cast<char**>(pstr_slot);
        if (pstr != nullptr && plen_slot != nullptr) {
            snap_.capture(*pstr, *plen_slot);
            res_.data_ = snap_.orig_pstr;
            res_.len_ = static_cast<std::size_t>(snap_.orig_slen);
        }
    }

    ~alloc_char_dummy_scope() noexcept {
        if (read_only_) {
            res_.data_ = nullptr;
            res_.len_ = 0;
            return;
        }
        if (pstr_slot_ != nullptr && plen_slot_ != nullptr) {
            snap_.commit_slot_if_changed(
                static_cast<char*>(res_.data_), res_.len_, pstr_slot_, plen_slot_);
            res_.data_ = nullptr;
            res_.len_ = 0;
        } else {
            res_.deallocate();
        }
    }

    fortran_char& ref() noexcept { return res_; }

private:
    fortran_char res_;
    char** pstr_slot_;
    f2c_len_t* plen_slot_;
    detail::gfortran_char_slot_snapshot snap_{};
    bool read_only_;
#endif

    alloc_char_dummy_scope(const alloc_char_dummy_scope&) = delete;
    alloc_char_dummy_scope& operator=(const alloc_char_dummy_scope&) = delete;
    alloc_char_dummy_scope(alloc_char_dummy_scope&&) = delete;
    alloc_char_dummy_scope& operator=(alloc_char_dummy_scope&&) = delete;
};

// Callee-side RAII scope binding a deferred-length POINTER CHARACTER dummy
// argument's Fortran ABI slot to a local fstring_view object (non-owning).
class ptr_char_dummy_scope {
public:
#ifdef F2C_ABI_IFORT
    ptr_char_dummy_scope(void* desc_slot, bool intent_out, bool intent_in = false) noexcept
        : desc_(intent_in ? nullptr : static_cast<detail::ifort_alloc_char_desc*>(desc_slot)) {
        auto* src = static_cast<detail::ifort_alloc_char_desc*>(desc_slot);
        if (src != nullptr && !intent_out && detail::ifort_char_desc_is_active(*src)) {
            res_.bind_to(detail::ifort_char_desc_read_view(*src));
        } else {
            res_ = nullptr;
        }
    }

    ~ptr_char_dummy_scope() noexcept {
        if (desc_ == nullptr) return;
        detail::ifort_char_desc_store_ptr(*desc_, res_.data(), res_.len());
    }

    fstring_view& ref() noexcept { return res_; }

private:
    fstring_view res_;
    detail::ifort_alloc_char_desc* desc_;
#else
    ptr_char_dummy_scope(void* pstr_slot, f2c_len_t* plen_slot, bool intent_out, bool intent_in = false) noexcept
        : pstr_slot_(intent_in ? nullptr : static_cast<char**>(pstr_slot)),
          plen_slot_(intent_in ? nullptr : plen_slot),
          read_only_(intent_in) {
        auto* pstr = static_cast<char**>(pstr_slot);
        if (pstr != nullptr && plen_slot != nullptr) {
            snap_.capture(*pstr, *plen_slot);
            if (!intent_out && snap_.orig_pstr != nullptr) {
                res_.bind_to(fstring_view(snap_.orig_pstr, snap_.orig_slen));
            } else {
                res_ = nullptr;
            }
        }
    }

    ~ptr_char_dummy_scope() noexcept {
        if (read_only_) return;
        snap_.commit_slot_if_changed(
            const_cast<char*>(res_.data()), res_.len(), pstr_slot_, plen_slot_);
    }

    fstring_view& ref() noexcept { return res_; }

private:
    fstring_view res_;
    char** pstr_slot_;
    f2c_len_t* plen_slot_;
    detail::gfortran_char_slot_snapshot snap_{};
    bool read_only_;
#endif

    ptr_char_dummy_scope(const ptr_char_dummy_scope&) = delete;
    ptr_char_dummy_scope& operator=(const ptr_char_dummy_scope&) = delete;
    ptr_char_dummy_scope(ptr_char_dummy_scope&&) = delete;
    ptr_char_dummy_scope& operator=(ptr_char_dummy_scope&&) = delete;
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

// Tag a by-reference scalar argument (notably void* / C_PTR / C_FUNPTR)
// so f2c::detail::to_abi_arg takes the variable's address via f2c_arg
// instead of forwarding the pointer value as an already-addressed ABI slot.
template <typename T>
struct abi_ref_arg {
    T&& ref;
};

template <typename T>
inline abi_ref_arg<T> abi_ref(T&& ref) noexcept {
    return {std::forward<T>(ref)};
}

namespace detail {

template <typename T>
struct is_intent_out_arg : std::false_type {};

template <typename T>
struct is_intent_out_arg<intent_out_arg<T>> : std::true_type {};

template <typename T>
struct is_abi_ref_arg : std::false_type {};

template <typename T>
struct is_abi_ref_arg<abi_ref_arg<T>> : std::true_type {};

template <typename T>
struct is_abi_char : std::bool_constant<is_char_abi_scalar_v<T>> {};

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
    } else if constexpr (is_abi_ref_arg<Dec>::value) {
        return f2c_arg(arg.ref);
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
    using tuple_type = std::tuple<Params...>;
};

template <typename Ret, typename... Params>
struct abi_fn_params<Ret(Params...) noexcept> {
    using tuple_type = std::tuple<Params...>;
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
    if constexpr (sizeof...(Args) == 0) {
        return std::forward<Fn>(fn)();
    } else {
        (prepare_intent_out(args), ...);
        using FnSig = std::remove_pointer_t<std::decay_t<Fn>>;
        using Params = typename abi_fn_params<FnSig>::tuple_type;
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
