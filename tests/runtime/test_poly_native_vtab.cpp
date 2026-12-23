// Track 6B probe: verify gfortran synthetic vtable layout, _def_init, _copy,
// _final (scalar + contiguous array + strided scalar fallback), _deallocate
// deferral, TBP slot ordering (reference order & BST post-order completion),
// native-vtab-available registration/resolution, and Intel (F2C_ABI_IFORT)
// dyntype/tbplist/infolist contracts.
#include "runtime/common.h"
#include "check.h"

#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <type_traits>
#include <vector>

namespace {

int g_base_eval_calls = 0;
int g_ext_eval_calls = 0;
int g_ext_scalar_finals = 0;
int g_ext_array_finals = 0;
f2c_i4 g_ext_last_array_sum = 0;

void fn_base_alpha() {}
void fn_base_beta() { ++g_base_eval_calls; }
void fn_base_gamma() {}
void fn_ext_beta() { ++g_ext_eval_calls; }
void fn_ext_delta() {}
#ifndef F2C_ABI_IFORT
void fn_native_only() {}
#endif

struct BaseT {
    f2c_i4 base_id = 11;
};

struct ExtWithAlloc {
    BaseT base;
    f2c_i4 k = 37;
    f2c::fortran_array<f2c_i4, 1> vals;

    ExtWithAlloc() = default;
    ExtWithAlloc(const ExtWithAlloc&) = default;
    ExtWithAlloc& operator=(const ExtWithAlloc& rhs) {
        if (this == &rhs) return *this;
        base = rhs.base;
        k = rhs.k;
        vals = rhs.vals;
        return *this;
    }
    ExtWithAlloc& operator=(ExtWithAlloc&&) = default;
    ~ExtWithAlloc() = default;
};

struct NativeExt {
    BaseT base;
    f2c_i4 tag_val = 9;
};

#ifndef F2C_ABI_IFORT
struct FakeNativeVtab {
    f2c::poly_gfortran_vtab hdr;
    const void* slots[3];
};

const FakeNativeVtab g_parent_native_vt = {
    {0, 0, sizeof(BaseT), nullptr, nullptr, nullptr, nullptr, nullptr},
    {
        nullptr,  // slot 0: DEFERRED alpha (unknown from parent vtab alone)
        reinterpret_cast<const void*>(&fn_base_gamma),  // slot 1: gamma
        reinterpret_cast<const void*>(&fn_base_beta),   // slot 2: beta (BST root)
    }
};

const FakeNativeVtab g_native_ext_vt = {
    {12345, 0, sizeof(NativeExt), &g_parent_native_vt, nullptr, nullptr, nullptr, nullptr},
    {
        reinterpret_cast<const void*>(&fn_native_only),
        nullptr,
        nullptr,
    }
};
#endif

}  // namespace

namespace f2c {

template<>
struct poly_parent<ExtWithAlloc> {
    using type = BaseT;
};

template<>
struct poly_parent<NativeExt> {
    using type = BaseT;
};

template<>
struct poly_bindings<BaseT> {
    static const poly_binding* table(size_t& n) {
        static const poly_binding tbl[] = {
            {"beta", reinterpret_cast<void*>(&fn_base_beta)},
            {"alpha", reinterpret_cast<void*>(&fn_base_alpha)},
            {"gamma", reinterpret_cast<void*>(&fn_base_gamma)},
        };
        n = sizeof(tbl) / sizeof(tbl[0]);
        return tbl;
    }
};

template<>
struct poly_bindings<ExtWithAlloc> {
    static const poly_binding* table(size_t& n) {
        static const poly_binding tbl[] = {
            {"beta", reinterpret_cast<void*>(&fn_ext_beta)},
            {"delta", reinterpret_cast<void*>(&fn_ext_delta)},
        };
        n = sizeof(tbl) / sizeof(tbl[0]);
        return tbl;
    }
};

template<>
struct poly_final<ExtWithAlloc> {
    static constexpr bool has = true;
    static constexpr bool has_array = true;

    static void scalar(void* p) {
        auto* e = static_cast<ExtWithAlloc*>(p);
        ++g_ext_scalar_finals;
        (void)e;
    }

    static bool array(void* p, const ptrdiff_t* extents, const ptrdiff_t* /*lbs*/,
                      int rank, size_t byte_stride) {
        if (rank != 1) return false;
        ++g_ext_array_finals;
        f2c_i4 total = 0;
        const auto* base = static_cast<const unsigned char*>(p);
        for (ptrdiff_t i = 0; i < extents[0]; ++i) {
            const auto* elem = reinterpret_cast<const ExtWithAlloc*>(
                base + static_cast<size_t>(i) * byte_stride);
            total += elem->k;
        }
        g_ext_last_array_sum = total;
        return true;
    }
};

#ifdef F2C_ABI_IFORT
template<>
struct poly_ifort_type_name<BaseT> {
    static const char* value() { return "TEST_MOD_MP_BASE_T"; }
};

template<>
struct poly_ifort_type_name<ExtWithAlloc> {
    static const char* value() { return "TEST_MOD_MP_EXT_WITH_ALLOC"; }
};

template<>
struct poly_ifort_type_name<NativeExt> {
    static const char* value() { return "TEST_MOD_MP_NATIVE_EXT"; }
};
#else
template<>
struct poly_gfortran_type_name<BaseT> {
    static const char* value() { return "test_mod_Base_t"; }
};

template<>
struct poly_gfortran_type_name<ExtWithAlloc> {
    static const char* value() { return "test_mod_Ext_with_alloc"; }
};

template<>
struct poly_gfortran_binding_order<ExtWithAlloc> {
    static const char* const* names(size_t& n) {
        static const char* const ord[] = {"gamma", "delta", "beta", "alpha"};
        n = sizeof(ord) / sizeof(ord[0]);
        return ord;
    }
};

template<>
struct poly_native_vtab<NativeExt> {
    static const void* ptr() {
        return static_cast<const void*>(&g_native_ext_vt);
    }
};
#endif

}  // namespace f2c

namespace {

#ifndef F2C_ABI_IFORT
template<typename Fn>
Fn load_fn_ptr(const void* raw) {
    Fn fn = nullptr;
    static_assert(sizeof(fn) == sizeof(raw));
    std::memcpy(&fn, &raw, sizeof(fn));
    return fn;
}

void check_gfortran_vtab_contracts() {
    static_assert(sizeof(f2c::poly_gfortran_vtab) == 56);
    static_assert(offsetof(f2c::poly_gfortran_vtab, hash) == 0x00);
    static_assert(offsetof(f2c::poly_gfortran_vtab, size) == 0x08);
    static_assert(offsetof(f2c::poly_gfortran_vtab, extends) == 0x10);
    static_assert(offsetof(f2c::poly_gfortran_vtab, def_init) == 0x18);
    static_assert(offsetof(f2c::poly_gfortran_vtab, copy) == 0x20);
    static_assert(offsetof(f2c::poly_gfortran_vtab, final) == 0x28);
    static_assert(offsetof(f2c::poly_gfortran_vtab, deallocate) == 0x30);
    static_assert(!std::is_trivially_copy_assignable_v<ExtWithAlloc>);

    const f2c::poly_type* base_tag = f2c::poly_tag_derived<BaseT>();
    const f2c::poly_type* ext_tag = f2c::poly_tag_derived<ExtWithAlloc>();
    CHECK(base_tag != nullptr && ext_tag != nullptr);
    CHECK(base_tag->native_vtab != nullptr);
    CHECK(ext_tag->native_vtab != nullptr);

    const auto* vt = static_cast<const f2c::poly_gfortran_vtab*>(ext_tag->native_vtab);
    CHECK_EQ(vt->hash, f2c::poly_gfortran_type_hash("test_mod_Ext_with_alloc"));
    CHECK_EQ(vt->size, static_cast<uint64_t>(sizeof(ExtWithAlloc)));
    CHECK(vt->extends == base_tag->native_vtab);
    CHECK(vt->def_init != nullptr);
    CHECK(vt->copy != nullptr);
    CHECK(vt->final != nullptr);
    // Deferred per plan §2.6 until a concrete native consumer is evidenced.
    CHECK(vt->deallocate == nullptr);

    // 1) Reference binding order: {"gamma", "delta", "beta", "alpha"}
    const void* const* slots = reinterpret_cast<const void* const*>(
        static_cast<const unsigned char*>(ext_tag->native_vtab)
        + sizeof(f2c::poly_gfortran_vtab));
    CHECK(slots[0] == reinterpret_cast<const void*>(&fn_base_gamma));
    CHECK(slots[1] == reinterpret_cast<const void*>(&fn_ext_delta));
    CHECK(slots[2] == reinterpret_cast<const void*>(&fn_ext_beta));
    CHECK(slots[3] == reinterpret_cast<const void*>(&fn_base_alpha));

    // 2) BST post-order completion fallback (DEFERRED null slot on parent)
    f2c::poly_type fake_parent{};
    fake_parent.native_vtab = &g_parent_native_vt;
    std::vector<const char*> names = {"beta", "alpha", "gamma"};
    std::vector<const void*> addrs = {
        reinterpret_cast<const void*>(&fn_base_beta),
        reinterpret_cast<const void*>(&fn_base_alpha),
        reinterpret_cast<const void*>(&fn_base_gamma),
    };
    f2c::poly_gfortran_order_parent(&fake_parent, names, addrs);
    CHECK(std::strcmp(names[0], "alpha") == 0);
    CHECK(std::strcmp(names[1], "gamma") == 0);
    CHECK(std::strcmp(names[2], "beta") == 0);
    CHECK(addrs[0] == reinterpret_cast<const void*>(&fn_base_alpha));
    CHECK(addrs[1] == reinterpret_cast<const void*>(&fn_base_gamma));
    CHECK(addrs[2] == reinterpret_cast<const void*>(&fn_base_beta));

    // 3) _def_init simulates native allocate(copy, mold=src)
    ExtWithAlloc src;
    src.base.base_id = 77;
    src.k = 91;
    src.vals.resize(3);
    src.vals(1) = 10;
    src.vals(2) = 20;
    src.vals(3) = 30;

    void* mold_raw = std::malloc(static_cast<size_t>(vt->size));
    CHECK(mold_raw != nullptr);
    std::memcpy(mold_raw, vt->def_init, static_cast<size_t>(vt->size));
    auto* mold = static_cast<ExtWithAlloc*>(mold_raw);
    CHECK_EQ(mold->base.base_id, 11);
    CHECK_EQ(mold->k, 37);
    CHECK(!mold->vals.is_allocated());
    CHECK_EQ(src.k, 91);
    std::free(mold_raw);

    // 4) _copy simulates native allocate(copy, source=src)
    using copy_fn_t = void (*)(const void*, void*);
    using final_fn_t = int32_t (*)(void*, int64_t, int8_t);
    auto copy_fn = load_fn_ptr<copy_fn_t>(vt->copy);
    auto final_fn = load_fn_ptr<final_fn_t>(vt->final);

    void* copy_raw = std::malloc(static_cast<size_t>(vt->size));
    CHECK(copy_raw != nullptr);
    copy_fn(&src, copy_raw);
    auto* copied = static_cast<ExtWithAlloc*>(copy_raw);
    CHECK_EQ(copied->base.base_id, 77);
    CHECK_EQ(copied->k, 91);
    CHECK(copied->vals.is_allocated());
    CHECK(copied->vals.base() != src.vals.base());
    CHECK_EQ(copied->vals(1), 10);
    CHECK_EQ(copied->vals(3), 30);

    // Mutate and deallocate source; copy must stay independent
    src.vals(2) = -999;
    src.vals.deallocate();
    CHECK_EQ(copied->vals(2), 20);

    // 5) _final simulates native scalar deallocate(copy)
    g_ext_scalar_finals = 0;
    g_ext_array_finals = 0;
    f2c::poly_gfortran_array_hdr scalar_desc{};
    scalar_desc.data = copy_raw;
    scalar_desc.dtype.elem_len = sizeof(ExtWithAlloc);
    scalar_desc.dtype.rank = 0;
    CHECK_EQ(final_fn(&scalar_desc, static_cast<int64_t>(sizeof(ExtWithAlloc)), 0), 0);
    CHECK_EQ(g_ext_scalar_finals, 1);
    CHECK_EQ(g_ext_array_finals, 0);
    CHECK(!copied->vals.is_allocated());
    std::free(copy_raw);

    // 6) _final on rank-1 array invokes rank-1 final AND resets allocatable components
    struct Rank1Desc {
        f2c::poly_gfortran_array_hdr hdr;
        f2c::poly_gfortran_array_dim dim[1];
    };
    ExtWithAlloc* arr_raw = static_cast<ExtWithAlloc*>(
        std::malloc(3 * sizeof(ExtWithAlloc)));
    CHECK(arr_raw != nullptr);
    for (int i = 0; i < 3; ++i) {
        ::new (&arr_raw[i]) ExtWithAlloc();
        arr_raw[i].k = 10 * (i + 1);
        arr_raw[i].vals.resize(2);
        arr_raw[i].vals(1) = i + 1;
        arr_raw[i].vals(2) = i + 2;
    }
    Rank1Desc r1{};
    r1.hdr.data = arr_raw;
    r1.hdr.dtype.elem_len = sizeof(ExtWithAlloc);
    r1.hdr.dtype.rank = 1;
    r1.dim[0].stride = 1;
    r1.dim[0].lbound = 1;
    r1.dim[0].ubound = 3;
    g_ext_scalar_finals = 0;
    g_ext_array_finals = 0;
    g_ext_last_array_sum = 0;
    CHECK_EQ(final_fn(&r1, static_cast<int64_t>(sizeof(ExtWithAlloc)), 0), 0);
    CHECK_EQ(g_ext_array_finals, 1);
    CHECK_EQ(g_ext_scalar_finals, 0);
    CHECK_EQ(g_ext_last_array_sum, 60);
    for (int i = 0; i < 3; ++i) {
        CHECK(!arr_raw[i].vals.is_allocated());
    }
    std::free(arr_raw);

    // 6b) _final scalar fallback with strided rank-2 descriptor (poly_final::array
    // declines rank != 1, exercising element walk + byte_stride scaling + reset)
    struct Rank2Desc {
        f2c::poly_gfortran_array_hdr hdr;
        f2c::poly_gfortran_array_dim dim[2];
    };
    ExtWithAlloc* arr2_raw = static_cast<ExtWithAlloc*>(
        std::malloc(4 * sizeof(ExtWithAlloc)));
    CHECK(arr2_raw != nullptr);
    for (int i = 0; i < 4; ++i) {
        ::new (&arr2_raw[i]) ExtWithAlloc();
        arr2_raw[i].k = i + 1;
        arr2_raw[i].vals.resize(1);
        arr2_raw[i].vals(1) = i + 10;
    }
    Rank2Desc r2{};
    r2.hdr.data = arr2_raw;
    r2.hdr.dtype.elem_len = sizeof(ExtWithAlloc);
    r2.hdr.dtype.rank = 2;
    r2.dim[0].stride = 1;
    r2.dim[0].lbound = 1;
    r2.dim[0].ubound = 2;
    r2.dim[1].stride = 2;
    r2.dim[1].lbound = 1;
    r2.dim[1].ubound = 2;
    g_ext_scalar_finals = 0;
    g_ext_array_finals = 0;
    CHECK_EQ(final_fn(&r2, static_cast<int64_t>(sizeof(ExtWithAlloc)), 0), 0);
    CHECK_EQ(g_ext_array_finals, 0);
    CHECK_EQ(g_ext_scalar_finals, 4);
    for (int i = 0; i < 4; ++i) {
        CHECK(!arr2_raw[i].vals.is_allocated());
    }
    std::free(arr2_raw);

    // 7) Native-vtab-available path uses native vtab without synthesizing
    const f2c::poly_type* nat_tag = f2c::poly_tag_derived<NativeExt>();
    CHECK(nat_tag->native_vtab == static_cast<const void*>(&g_native_ext_vt));
    CHECK(f2c::resolve_poly_tag(&g_native_ext_vt) == nat_tag);
}
#else
void check_ifort_type_info_contracts() {
    static_assert(sizeof(f2c::class_desc<BaseT>) == 128);
    static_assert(sizeof(f2c::poly) == 128);
    static_assert(offsetof(f2c::class_desc<BaseT>, data) == 0x00);
    static_assert(offsetof(f2c::class_desc<BaseT>, _ifort_elem_len) == 0x08);
    static_assert(offsetof(f2c::class_desc<BaseT>, _ifort_flags) == 0x18);
    static_assert(offsetof(f2c::class_desc<BaseT>, _ifort_dyntype) == 0x30);
    static_assert(offsetof(f2c::class_desc<BaseT>, _ifort_tbplist) == 0x38);
    static_assert(offsetof(f2c::class_desc<BaseT>, _ifort_info_list) == 0x68);
    static_assert(offsetof(f2c::class_desc<BaseT>, type_info) == 0x78);

    const f2c::poly_type* base_tag = f2c::poly_tag_derived<BaseT>();
    const f2c::poly_type* ext_tag = f2c::poly_tag_derived<ExtWithAlloc>();
    CHECK(base_tag != nullptr && ext_tag != nullptr);

    // dyntype name and parent chain
    CHECK(ext_tag->ifort_dyntype != nullptr);
    CHECK(std::strcmp(ext_tag->ifort_dyntype->name, "TEST_MOD_MP_EXT_WITH_ALLOC") == 0);
    CHECK(ext_tag->ifort_dyntype->parent == base_tag->ifort_dyntype);
    CHECK(f2c::poly_lookup_ifort_dyntype(ext_tag->ifort_dyntype) == ext_tag);

    // Name-based fallback lookup for a separate native dyntype instance
    const f2c::ifort_dyntype_t native_like = {"TEST_MOD_MP_EXT_WITH_ALLOC", nullptr};
    CHECK(f2c::poly_lookup_ifort_dyntype(&native_like) == ext_tag);

    // tbplist order: parent {"beta", "alpha", "gamma"} with beta overridden + delta appended
    CHECK(ext_tag->ifort_tbplist != nullptr);
    CHECK(ext_tag->ifort_tbplist[0] == reinterpret_cast<const void*>(&fn_ext_beta));
    CHECK(ext_tag->ifort_tbplist[1] == reinterpret_cast<const void*>(&fn_base_alpha));
    CHECK(ext_tag->ifort_tbplist[2] == reinterpret_cast<const void*>(&fn_base_gamma));
    CHECK(ext_tag->ifort_tbplist[3] == reinterpret_cast<const void*>(&fn_ext_delta));

    // info_list default initialization template
    CHECK(ext_tag->ifort_info_list != nullptr);
    CHECK_EQ(ext_tag->ifort_info_list->count, static_cast<uint64_t>(1));
    CHECK(ext_tag->ifort_info_list->def_init != nullptr);
    const auto* def = static_cast<const ExtWithAlloc*>(ext_tag->ifort_info_list->def_init);
    CHECK_EQ(def->base.base_id, 11);
    CHECK_EQ(def->k, 37);
    CHECK(!def->vals.is_allocated());
}
#endif

}  // namespace

int main() {
#ifndef F2C_ABI_IFORT
    check_gfortran_vtab_contracts();
#else
    check_ifort_type_info_contracts();
#endif
    return rt_check::done();
}
