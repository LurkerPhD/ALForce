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

namespace detail {

inline int _clamp_ptr_rank(int r) noexcept {
    return (r > 0 ? (r <= 7 ? r : 7) : 0);
}

template <int Rank>
struct ptr_desc_snapshot {
    static constexpr int _slots = (Rank > 0 ? Rank : 7);
    int rank;
    bool assoc;
    const void* data;
    std::size_t elem_len;
    ptrdiff_t ext[_slots];
    ptrdiff_t lbs[_slots];
    ptrdiff_t steps[_slots];

    ptr_desc_snapshot() noexcept : rank(Rank > 0 ? Rank : 0), assoc(false), data(nullptr), elem_len(0) {}

    template <typename T>
    void capture(const fortran_array<T, Rank>& desc) noexcept {
        rank = (Rank > 0 ? Rank : _clamp_ptr_rank(desc.rank()));
        assoc = desc.is_associated();
        data = desc._data_ptr();
        elem_len = desc.elem_storage_size();
        for (int k = 0; k < rank; ++k) {
            ext[k] = desc.extent(k);
            lbs[k] = desc.lbound(k);
            steps[k] = desc.elem_stride(k);
        }
    }

    template <typename T>
    bool matches_desc(const fortran_array<T, Rank>& desc) const noexcept {
        const int r = (Rank > 0 ? Rank : _clamp_ptr_rank(desc.rank()));
        if (rank != r || assoc != desc.is_associated()) return false;
        if (!assoc) return true;
        if (data != desc._data_ptr() || elem_len != desc.elem_storage_size()) return false;
        for (int k = 0; k < r; ++k) {
            if (ext[k] != desc.extent(k) || lbs[k] != desc.lbound(k) ||
                steps[k] != desc.elem_stride(k)) {
                return false;
            }
        }
        return true;
    }

    template <typename T, int R2>
    bool matches_ptr(const ptr_array<T, R2>& p) const noexcept {
        if (assoc != p.assoc_) return false;
        if (!assoc) return true;
        const int r = (Rank > 0 ? Rank : _clamp_ptr_rank(p.rank()));
        if (rank != r) return false;
        if (data != static_cast<const void*>(p.data())) return false;
        if constexpr (fortran_array<T, Rank>::_is_char_marker) {
            if (elem_len != p.elem_len()) return false;
        }
        for (int k = 0; k < r; ++k) {
            if (ext[k] != static_cast<ptrdiff_t>(p.extent(k)) ||
                lbs[k] != static_cast<ptrdiff_t>(p.lbound(k)) ||
                steps[k] != p.elem_stride(k)) {
                return false;
            }
        }
        return true;
    }
};

template <typename DescT>
inline void clear_desc_with_rank(fortran_array<DescT, 0>& desc, int raw_rank) noexcept {
    void* raw = static_cast<void*>(&desc);
    switch (_clamp_ptr_rank(raw_rank)) {
        case 1: static_cast<fortran_array<DescT, 1>*>(raw)->rebind_from(fortran_array<DescT, 1>{}); return;
        case 2: static_cast<fortran_array<DescT, 2>*>(raw)->rebind_from(fortran_array<DescT, 2>{}); return;
        case 3: static_cast<fortran_array<DescT, 3>*>(raw)->rebind_from(fortran_array<DescT, 3>{}); return;
        case 4: static_cast<fortran_array<DescT, 4>*>(raw)->rebind_from(fortran_array<DescT, 4>{}); return;
        case 5: static_cast<fortran_array<DescT, 5>*>(raw)->rebind_from(fortran_array<DescT, 5>{}); return;
        case 6: static_cast<fortran_array<DescT, 6>*>(raw)->rebind_from(fortran_array<DescT, 6>{}); return;
        case 7: static_cast<fortran_array<DescT, 7>*>(raw)->rebind_from(fortran_array<DescT, 7>{}); return;
        default: desc.rebind_from(fortran_array<DescT, 0>{}); return;
    }
}

template <typename DescT, int Rank, typename PtrT, int R2,
          typename = std::enable_if_t<_ptr_elem_like_v<DescT, PtrT>>>
inline void store_desc_from_ptr_array(fortran_array<DescT, Rank>& desc,
                                      const ptr_array<PtrT, R2>& src) noexcept {
    if constexpr (Rank == 0) {
        void* raw = static_cast<void*>(&desc);
        switch (_clamp_ptr_rank(src.rank())) {
            case 1: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 1>*>(raw), src); return;
            case 2: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 2>*>(raw), src); return;
            case 3: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 3>*>(raw), src); return;
            case 4: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 4>*>(raw), src); return;
            case 5: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 5>*>(raw), src); return;
            case 6: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 6>*>(raw), src); return;
            case 7: store_desc_from_ptr_array(*static_cast<fortran_array<DescT, 7>*>(raw), src); return;
            default: desc.rebind_from(fortran_array<DescT, 0>{}); return;
        }
    } else {
        if (!src.assoc_) {
            desc.rebind_from(fortran_array<DescT, Rank>{});
            return;
        }
        ptrdiff_t extents[Rank] = {};
        ptrdiff_t lbs[Rank] = {};
        ptrdiff_t steps[Rank] = {};
        bool has_steps = false;
        for (int k = 0; k < 7; ++k) {
            if (src.steps_[k] != 0) { has_steps = true; break; }
        }
        if (!has_steps) {
            ptrdiff_t run = static_cast<ptrdiff_t>(src.stride_);
            for (int k = 0; k < Rank; ++k) {
                const ptrdiff_t e = src.extent(k);
                extents[k] = e;
                lbs[k] = src.lbound(k);
                steps[k] = run;
                run *= (e > 0 ? e : 0);
            }
        } else {
            for (int k = 0; k < Rank; ++k) {
                extents[k] = src.extent(k);
                lbs[k] = src.lbound(k);
                steps[k] = src.elem_stride(k);
            }
        }
        DescT* base = _ptr_bind_base<DescT>(const_cast<PtrT*>(src.data()));
        if constexpr (fortran_array<DescT, Rank>::_is_char_marker) {
            desc.rebind_from(fortran_array<DescT, Rank>::from_strides(
                base, extents, lbs, steps, src.elem_len()));
        } else {
            desc.rebind_from(fortran_array<DescT, Rank>::from_strides(
                base, extents, lbs, steps));
        }
    }
}

template <typename PtrT, int R2, typename DescT, int Rank,
          typename = std::enable_if_t<_ptr_elem_like_v<PtrT, DescT>>>
inline void load_ptr_array_from_desc(ptr_array<PtrT, R2>& dst,
                                     const fortran_array<DescT, Rank>& desc,
                                     bool steps_cleared = false) noexcept {
    const int r = (Rank > 0 ? Rank : _clamp_ptr_rank(desc.rank()));
    if (!desc.is_associated()) {
        dst.nullify();
        if constexpr (R2 == 0) {
            dst.decl_rank_ = r;
        }
        return;
    }
    int steps[7];
    std::size_t total = (r > 0 ? 1 : 0);
    bool is_contig = (r > 0);
    std::size_t run = 1;
    for (int k = 0; k < r && k < 7; ++k) {
        const ptrdiff_t e = desc.extent(k);
        dst.ext_[k] = static_cast<int>(e);
        dst.lbs_[k] = static_cast<int>(desc.lbound(k));
        steps[k] = static_cast<int>(desc.elem_stride(k));
        const std::size_t ue = static_cast<std::size_t>(e > 0 ? e : 0);
        if (e <= 0 || static_cast<ptrdiff_t>(steps[k]) != static_cast<ptrdiff_t>(run)) {
            is_contig = false;
        }
        run *= ue;
        total *= ue;
    }
    dst.data_ = _ptr_bind_base<PtrT>(const_cast<DescT*>(desc.base()));
    dst.size_ = total;
    dst.assoc_ = true;
    dst.owns_ = false;
    if constexpr (R2 == 0) {
        dst.decl_rank_ = r;
    }
    if constexpr (_ptr_runtime_char_v<PtrT>) {
        if (!dst.len_bound_) dst.elem_ = static_cast<std::size_t>(desc.elem_len_bytes());
    }
    if (r > 0) {
        dst.lb_ = dst.lbs_[0];
        dst.stride_ = (r == 1 ? steps[0] : 1);
    } else {
        dst.lb_ = 1;
        dst.stride_ = 1;
    }
    dst.ndim_ = (r > 0 && r <= 7) ? r : 0;
    if (!is_contig) {
        for (int k = 0; k < r && k < 7; ++k) dst.steps_[k] = steps[k];
        if (!steps_cleared) {
            for (int k = r; k < 7; ++k) dst.steps_[k] = 0;
        }
    } else if (!steps_cleared) {
        for (int k = 0; k < 7; ++k) dst.steps_[k] = 0;
    }
}

}  // namespace detail

// Caller-side RAII adapter passing a local f2c::ptr_array<T, Rank> through a
// native Fortran array descriptor ABI slot.  Rank == 0 represents an
// assumed-rank dummy slot whose descriptor storage holds up to 7 dimensions.
template <typename T, int Rank>
class ptr_array_dummy_arg {
public:
    using desc_type = fortran_array<T, Rank>;
    using desc_storage_type = fortran_array<T, (Rank > 0 ? Rank : 7)>;

    ptr_array_dummy_arg() noexcept = default;

    template <typename ElemT, int R2,
              typename = std::enable_if_t<_ptr_elem_like_v<T, ElemT>>>
    void bind(ptr_array<ElemT, R2>& actual, bool intent_out = false) noexcept {
        actual_ = &actual;
        intent_out_ = intent_out;
        writeback_ = [](void* target, const desc_type& desc) noexcept {
            detail::load_ptr_array_from_desc(
                *static_cast<ptr_array<ElemT, R2>*>(target), desc);
        };
        if (intent_out) {
            if constexpr (Rank == 0) {
                detail::clear_desc_with_rank(_desc_view(), actual.rank());
            } else {
                desc_.rebind_from(desc_type{});
            }
        } else {
            detail::store_desc_from_ptr_array(_desc_view(), actual);
            snap_.capture(_desc_view());
        }
    }

    template <typename ElemT, int R2,
              typename = std::enable_if_t<_ptr_elem_like_v<T, ElemT>>>
    void bind_readonly(const ptr_array<ElemT, R2>& actual) noexcept {
        actual_ = nullptr;
        writeback_ = nullptr;
        intent_out_ = false;
        detail::store_desc_from_ptr_array(_desc_view(), actual);
    }

    ~ptr_array_dummy_arg() noexcept {
        if (actual_ != nullptr && writeback_ != nullptr &&
            (intent_out_ || !snap_.matches_desc(_desc_view()))) {
            writeback_(actual_, _desc_view());
        }
    }

    void* abi_desc() noexcept { return static_cast<void*>(&desc_); }

private:
    desc_type& _desc_view() noexcept {
        return *static_cast<desc_type*>(static_cast<void*>(&desc_));
    }
    const desc_type& _desc_view() const noexcept {
        return *static_cast<const desc_type*>(static_cast<const void*>(&desc_));
    }

    desc_storage_type desc_;
    void* actual_ = nullptr;
    void (*writeback_)(void*, const desc_type&) noexcept = nullptr;
    detail::ptr_desc_snapshot<Rank> snap_{};
    bool intent_out_ = false;

    ptr_array_dummy_arg(const ptr_array_dummy_arg&) = delete;
    ptr_array_dummy_arg& operator=(const ptr_array_dummy_arg&) = delete;
    ptr_array_dummy_arg(ptr_array_dummy_arg&&) = delete;
    ptr_array_dummy_arg& operator=(ptr_array_dummy_arg&&) = delete;
};

// Callee-side RAII scope binding a native Fortran array descriptor POINTER
// dummy ABI slot to a local f2c::ptr_array<T, Rank>.
template <typename T, int Rank>
class ptr_array_dummy_scope {
public:
    using desc_type = fortran_array<T, Rank>;
    using ptr_type = ptr_array<T, Rank>;

    ptr_array_dummy_scope(void* desc_slot, bool intent_out, bool intent_in = false) noexcept
        : desc_(intent_in ? nullptr : static_cast<desc_type*>(desc_slot)),
          intent_out_(intent_out) {
        auto* src = static_cast<desc_type*>(desc_slot);
        if (src != nullptr && !intent_out) {
            detail::load_ptr_array_from_desc(res_, *src, /*steps_cleared=*/true);
            if (!intent_in) snap_.capture(*src);
        } else {
            res_.nullify();
            if constexpr (Rank == 0) {
                if (src != nullptr) {
                    res_.decl_rank_ = detail::_clamp_ptr_rank(src->rank());
                }
            }
        }
    }

    ~ptr_array_dummy_scope() noexcept {
        if (desc_ == nullptr) return;
        if (intent_out_ || !snap_.matches_ptr(res_)) {
            detail::store_desc_from_ptr_array(*desc_, res_);
        }
    }

    ptr_type& ref() noexcept { return res_; }

private:
    ptr_type res_{};
    desc_type* desc_;
    detail::ptr_desc_snapshot<Rank> snap_{};
    bool intent_out_;

    ptr_array_dummy_scope(const ptr_array_dummy_scope&) = delete;
    ptr_array_dummy_scope& operator=(const ptr_array_dummy_scope&) = delete;
    ptr_array_dummy_scope(ptr_array_dummy_scope&&) = delete;
    ptr_array_dummy_scope& operator=(ptr_array_dummy_scope&&) = delete;
};

// Invoke an explicit-shape ARRAY-returning Fortran ABI procedure without an IIFE.
template <typename T, int R, typename Fn, typename... Args>
__attribute__((always_inline)) inline array<T, R> call_arr_ret(std::array<int, R> dims, Fn&& fn, Args&&... args) {
    array<T, R> _res(typename array<T, R>::_uninit_tag{}, dims);
    fn(result_slot<T, R>(_res).abi_arg(), std::forward<Args>(args)...);
    return _res;
}

// Invoke an ALLOCATABLE array-returning Fortran ABI procedure with a
// caller-initialized unallocated descriptor in the hidden first argument.
template <typename T, int Rank, typename Fn, typename... Args>
inline fortran_array<T, Rank> call_alloc_array_ret(Fn&& fn, Args&&... args) {
    fortran_array<T, Rank> _res{};
#ifdef F2C_ABI_IFORT
    _res._flags = 0x40000080;
#endif
    std::forward<Fn>(fn)(static_cast<void*>(&_res), std::forward<Args>(args)...);
    return _res;
}

// Callee-side RAII binder transferring a local fortran_array<T, Rank> result
// into the hidden first-argument descriptor slot of an ALLOCATABLE array
// function, ensuring entry deallocation per F2018 9.7.3.2.
template <typename T, int Rank>
class alloc_array_result_scope {
public:
    using desc_type = fortran_array<T, Rank>;

    alloc_array_result_scope(desc_type& res, void* desc_slot) noexcept
        : res_(res), desc_(static_cast<desc_type*>(desc_slot)) {
        if (desc_ != nullptr) {
#ifdef F2C_ABI_IFORT
            if ((desc_->_flags & 1) != 0 && desc_->base_addr != nullptr) {
                desc_->deallocate();
            } else {
                desc_->base_addr = nullptr;
                desc_->elem_len = 0;
                desc_->_reserved0 = 0;
                desc_->_flags = 0x40000080;
                desc_->_rank = Rank;
                desc_->_type = 0;
                for (int k = 0; k < Rank; ++k) {
                    desc_->dim[k] = {};
                }
            }
#else
            desc_->deallocate();
#endif
        }
    }

    ~alloc_array_result_scope() noexcept {
        if (desc_ != nullptr && res_.is_allocated()) {
            desc_->rebind_from(res_);
#ifdef F2C_ABI_IFORT
            res_.base_addr = nullptr;
            res_._flags = 0x40000080;
#else
            res_.data = nullptr;
            res_.offset = 0;
            res_.span = 0;
#endif
            for (int k = 0; k < Rank; ++k) {
                res_.dim[k] = {};
            }
        } else {
            res_.deallocate();
        }
    }

    alloc_array_result_scope(const alloc_array_result_scope&) = delete;
    alloc_array_result_scope& operator=(const alloc_array_result_scope&) = delete;
    alloc_array_result_scope(alloc_array_result_scope&&) = delete;
    alloc_array_result_scope& operator=(alloc_array_result_scope&&) = delete;

private:
    desc_type& res_;
    desc_type* desc_;
};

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
template <typename T, int Rank>
struct is_abi_char<fortran_array_alloc<T, Rank>> : is_abi_char<std::decay_t<T>> {};

template <typename T, typename = void>
struct is_abi_char_container : std::false_type {};

template <typename T>
struct is_abi_char_container<
    T,
    std::enable_if_t<is_f2c_array_v<T> && is_f2c_has_data_v<T>>>
    : is_abi_char<std::decay_t<f2c_elem_t<T>>> {};

template <typename T>
struct is_abi_char_container<
    T,
    std::enable_if_t<
        !(is_f2c_array_v<T> && is_f2c_has_data_v<T>),
        std::void_t<typename T::value_type,
                    decltype(std::declval<const T&>().data())>>>
    : is_abi_char<std::decay_t<typename T::value_type>> {};

template <typename T>
struct is_abi_char_arg
    : std::bool_constant<
          is_abi_char<std::decay_t<T>>::value ||
          is_abi_char_container<std::decay_t<T>>::value> {};

template <typename T, std::size_t M>
struct is_abi_char_arg<const T[M]>
    : std::bool_constant<std::is_same_v<std::remove_cv_t<T>, char> ||
                         is_abi_char<std::decay_t<T>>::value> {};

template <typename T, std::size_t M>
struct is_abi_char_arg<T[M]>
    : std::bool_constant<std::is_same_v<std::remove_cv_t<T>, char> ||
                         is_abi_char<std::decay_t<T>>::value> {};

template <typename T>
struct is_abi_char_arg<intent_out_arg<T>> : is_abi_char_arg<std::remove_reference_t<T>> {};

template <typename T>
struct is_abi_char_arg<abi_ref_arg<T>> : is_abi_char_arg<std::remove_reference_t<T>> {};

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
    } else if constexpr (is_abi_ref_arg<std::decay_t<Arg>>::value) {
        return abi_char_lens(arg.ref);
    } else if constexpr (std::is_array_v<Arg> &&
                         std::is_same_v<std::remove_cv_t<std::remove_extent_t<Arg>>, char>) {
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
