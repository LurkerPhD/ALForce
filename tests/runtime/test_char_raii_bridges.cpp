// Runtime probe for Track 4 RAII CHARACTER bridges: call_alloc_char_ret,
// alloc_char_result_scope, alloc_char_dummy_arg (allocatable & pointer),
// alloc_char_dummy_scope, and ptr_char_dummy_scope under both ABIs.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#include "runtime/common.h"
#include "runtime/f2c_call_helpers.h"

namespace {

using len_t = f2c::f2c_len_t;

int g_checks = 0;
int g_fails = 0;

void check(bool cond, const char* msg, int line) {
    ++g_checks;
    if (!cond) {
        std::fprintf(stderr, "FAIL line %d: %s\n", line, msg);
        ++g_fails;
    }
}

#define CHECK(cond) check((cond), #cond, __LINE__)

void free_abi_slot(
#ifdef F2C_ABI_IFORT
    f2c::detail::ifort_alloc_char_desc& d
#else
    char*& pstr, len_t& plen
#endif
) {
#ifdef F2C_ABI_IFORT
    f2c::detail::ifort_char_desc_free_and_reset(d, true);
#else
    if (pstr != nullptr) {
        std::free(pstr);
        pstr = nullptr;
    }
    plen = 0;
#endif
}

bool slot_eq(
#ifdef F2C_ABI_IFORT
    const f2c::detail::ifort_alloc_char_desc& d,
#else
    const char* pstr, len_t plen,
#endif
    const char* expected, std::size_t expected_len) {
#ifdef F2C_ABI_IFORT
    if (!f2c::detail::ifort_char_desc_is_active(d) || d.elem_len != expected_len) return false;
    return expected_len == 0 || std::memcmp(d.base_addr, expected, expected_len) == 0;
#else
    if (pstr == nullptr || static_cast<std::size_t>(plen) != expected_len) return false;
    return expected_len == 0 || std::memcmp(pstr, expected, expected_len) == 0;
#endif
}

bool slot_is_empty_unalloc(
#ifdef F2C_ABI_IFORT
    const f2c::detail::ifort_alloc_char_desc& d
#else
    const char* pstr, len_t plen
#endif
) {
#ifdef F2C_ABI_IFORT
    return !f2c::detail::ifort_char_desc_is_active(d) && d.base_addr == nullptr && d.elem_len == 0;
#else
    return pstr == nullptr && plen == 0;
#endif
}

void test_result_scope_and_call_ret() {
    // 1. Unallocated result
    auto fn_unalloc = [](
#ifdef F2C_ABI_IFORT
        void* desc
#else
        void* pstr, len_t* plen
#endif
    ) {
        f2c::fortran_char res;
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_result_scope scope(res, desc);
#else
        f2c::alloc_char_result_scope scope(res, pstr, plen);
#endif
    };
    auto r_unalloc = f2c::call_alloc_char_ret(fn_unalloc);
    CHECK(r_unalloc.len() == 0);

    // 2. Zero-length allocated result
    auto fn_empty = [](
#ifdef F2C_ABI_IFORT
        void* desc
#else
        void* pstr, len_t* plen
#endif
    ) {
        f2c::fortran_char res;
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_result_scope scope(res, desc);
#else
        f2c::alloc_char_result_scope scope(res, pstr, plen);
#endif
        res.assign("", 0);
    };
    auto r_empty = f2c::call_alloc_char_ret(fn_empty);
    CHECK(r_empty.len() == 0);

    // 3. Non-empty result
    auto fn_hello = [](
#ifdef F2C_ABI_IFORT
        void* desc
#else
        void* pstr, len_t* plen
#endif
    ) {
        f2c::fortran_char res;
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_result_scope scope(res, desc);
#else
        f2c::alloc_char_result_scope scope(res, pstr, plen);
#endif
        res.assign("hello", 5);
    };
    auto r_hello = f2c::call_alloc_char_ret(fn_hello);
    CHECK(r_hello.len() == 5 && std::memcmp(r_hello.data(), "hello", 5) == 0);

    // 4. Preexisting slot overwritten cleanly (ifort must free previous block)
#ifdef F2C_ABI_IFORT
    f2c::detail::ifort_alloc_char_desc desc{};
    f2c::detail::ifort_char_desc_store_alloc(desc, "old_value", 9);
    {
        f2c::fortran_char res;
        f2c::alloc_char_result_scope scope(res, &desc);
        CHECK(slot_is_empty_unalloc(desc));
        res.assign("new!", 4);
    }
    CHECK(slot_eq(desc, "new!", 4));
    free_abi_slot(desc);
#else
    char* pstr = static_cast<char*>(std::malloc(3));
    std::memcpy(pstr, "old", 3);
    len_t plen = 3;
    std::free(pstr);
    pstr = nullptr;
    plen = 0;
    {
        f2c::fortran_char res;
        f2c::alloc_char_result_scope scope(res, &pstr, &plen);
        res.assign("new!", 4);
    }
    CHECK(slot_eq(pstr, plen, "new!", 4));
    free_abi_slot(pstr, plen);
#endif
}

void test_dummy_arg_allocatable() {
    // Mutable reallocate: "ab" -> "wxyz"
    f2c::fortran_char s;
    s.assign("ab", 2);
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind(s);
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/false);
#else
        f2c::alloc_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/false);
#endif
        CHECK(callee.ref().len() == 2 && std::memcmp(callee.ref().data(), "ab", 2) == 0);
        callee.ref().assign("wxyz", 4);
    }
    CHECK(s.data_ != nullptr && s.len() == 4 && std::memcmp(s.data(), "wxyz", 4) == 0);

    // Mutable deallocate: "wxyz" -> unallocated
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind(s);
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/true);
#else
        f2c::alloc_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/false);
#endif
        callee.ref().deallocate();
    }
    CHECK(s.data_ == nullptr && s.len() == 0);

    // Aliased readonly bindings both see the original value and never free/mutate it
    s.assign("alias", 5);
    {
        f2c::alloc_char_dummy_arg a1, a2;
        a1.bind_readonly(s);
        a2.bind_readonly(s);
#ifdef F2C_ABI_IFORT
        f2c::alloc_char_dummy_scope c1(a1.abi_desc(), false, /*intent_in=*/true);
        f2c::alloc_char_dummy_scope c2(a2.abi_desc(), false, /*intent_in=*/true);
#else
        f2c::alloc_char_dummy_scope c1(a1.abi_pstr(), a1.abi_plen(), false, /*intent_in=*/true);
        f2c::alloc_char_dummy_scope c2(a2.abi_pstr(), a2.abi_plen(), false, /*intent_in=*/true);
#endif
        CHECK(c1.ref().len() == 5 && std::memcmp(c1.ref().data(), "alias", 5) == 0);
        CHECK(c2.ref().len() == 5 && std::memcmp(c2.ref().data(), "alias", 5) == 0);
    }
    CHECK(s.data_ != nullptr && s.len() == 5 && std::memcmp(s.data(), "alias", 5) == 0);
    s.deallocate();
}

void test_dummy_arg_pointer_and_ptr_scope() {
    char buf1[] = "target1";
    char buf2[] = "target2x";

    // Mutable rebind from stack buffer 1 to stack buffer 2 (MUST NEVER free either!)
    f2c::fstring_view ptr(buf1, 7);
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind(ptr);
#ifdef F2C_ABI_IFORT
        f2c::ptr_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/false);
#else
        f2c::ptr_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/false);
#endif
        CHECK(callee.ref().data() == buf1 && callee.ref().len() == 7);
        callee.ref().bind_to(f2c::fstring_view(buf2, 8));
    }
    CHECK(ptr.data() == buf2 && ptr.len() == 8);

    // intent_out starts disassociated even when incoming pointer is associated
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind(ptr);
#ifdef F2C_ABI_IFORT
        f2c::ptr_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/true);
#else
        f2c::ptr_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/true);
#endif
        CHECK(callee.ref().data() == nullptr);
        callee.ref().bind_to(f2c::fstring_view(buf1, 7));
    }
    CHECK(ptr.data() == buf1 && ptr.len() == 7);

    // Mutable nullify
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind(ptr);
#ifdef F2C_ABI_IFORT
        f2c::ptr_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/false);
#else
        f2c::ptr_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/false);
#endif
        callee.ref() = nullptr;
    }
    CHECK(ptr.data() == nullptr && ptr.len() == 0);

    // Readonly borrow leaves caller pointer intact
    ptr.bind_to(f2c::fstring_view(buf2, 8));
    {
        f2c::alloc_char_dummy_arg arg;
        arg.bind_readonly(ptr);
#ifdef F2C_ABI_IFORT
        f2c::ptr_char_dummy_scope callee(arg.abi_desc(), /*intent_out=*/false, /*intent_in=*/true);
#else
        f2c::ptr_char_dummy_scope callee(arg.abi_pstr(), arg.abi_plen(), /*intent_out=*/false, /*intent_in=*/true);
#endif
        CHECK(callee.ref().data() == buf2 && callee.ref().len() == 8);
        callee.ref() = nullptr;
    }
    CHECK(ptr.data() == buf2 && ptr.len() == 8);
    CHECK(std::memcmp(buf1, "target1", 7) == 0);
    CHECK(std::memcmp(buf2, "target2x", 8) == 0);
}

void test_dummy_scope_direct_slots() {
#ifdef F2C_ABI_IFORT
    f2c::detail::ifort_alloc_char_desc desc{};
    f2c::detail::ifort_char_desc_store_alloc(desc, "seed", 4);
    // intent_out clears incoming slot on entry and writes new value on exit
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&desc), /*intent_out=*/true);
        CHECK(slot_is_empty_unalloc(desc));
        CHECK(s.ref().data_ == nullptr);
        s.ref().assign("fresh", 5);
    }
    CHECK(slot_eq(desc, "fresh", 5));
    // intent_inout reads, mutates, writes back
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&desc), /*intent_out=*/false);
        CHECK(s.ref().len() == 5 && std::memcmp(s.ref().data(), "fresh", 5) == 0);
        s.ref().assign("updated!", 8);
    }
    CHECK(slot_eq(desc, "updated!", 8));
    // intent_inout deallocate clears slot
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&desc), /*intent_out=*/false);
        s.ref().deallocate();
    }
    CHECK(slot_is_empty_unalloc(desc));
#else
    char* pstr = static_cast<char*>(std::malloc(4));
    std::memcpy(pstr, "seed", 4);
    len_t plen = 4;
    // intent_inout reads, mutates, writes back
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&pstr), &plen, /*intent_out=*/false);
        CHECK(s.ref().len() == 4 && std::memcmp(s.ref().data(), "seed", 4) == 0);
        s.ref().assign("updated!", 8);
    }
    CHECK(slot_eq(pstr, plen, "updated!", 8));
    // intent_in reads, leaves slot unchanged (no double-free)
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&pstr), &plen, false, /*intent_in=*/true);
        CHECK(s.ref().len() == 8 && std::memcmp(s.ref().data(), "updated!", 8) == 0);
    }
    CHECK(slot_eq(pstr, plen, "updated!", 8));
    // intent_inout deallocate clears slot
    {
        f2c::alloc_char_dummy_scope s(static_cast<void*>(&pstr), &plen, /*intent_out=*/false);
        s.ref().deallocate();
    }
    CHECK(slot_is_empty_unalloc(pstr, plen));
#endif
}

}  // namespace

int main() {
    test_result_scope_and_call_ret();
    test_dummy_arg_allocatable();
    test_dummy_arg_pointer_and_ptr_scope();
    test_dummy_scope_direct_slots();
    std::printf("test_char_raii_bridges (%s): %d checks, %d failures\n",
#ifdef F2C_ABI_IFORT
                "ifort ABI",
#else
                "gfortran ABI",
#endif
                g_checks, g_fails);
    return g_fails == 0 ? 0 : 1;
}
