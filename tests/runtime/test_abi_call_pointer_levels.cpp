// Track 4a probe: verify all pointer indirection levels through f2c::abi_call.
//   1. Bare void* passes the pointer VALUE (by-value / already-addressed ABI slot).
//   2. f2c::abi_ref(p) passes &p (by-reference pointer variable, mutating caller's p).
//   3. nullptr passes a null ABI slot (absent OPTIONAL).
//   4. const char* and string literal still decay to the character buffer.
//   5. f2c::intent_out(a) still deallocates on entry before forwarding.

#include "runtime/common.h"
#include "runtime/f2c_call_helpers.h"
#include "check.h"

#include <cstring>

using namespace f2c;

static void take_ptr_by_value(void* p, void* out_seen) {
    *static_cast<void**>(out_seen) = p;
}

static void swap_ptr_by_ref(void* p_slot, void* new_target) {
    void** pp = static_cast<void**>(p_slot);
    *pp = new_target;
}

static void read_opt_slot(void* slot, void* out_present) {
    *static_cast<int*>(out_present) = (slot != nullptr) ? 1 : 0;
}

static void read_char_buf(void* p, void* out_first, f2c_len_t n) {
    const char* s = static_cast<const char*>(p);
    *static_cast<int*>(out_first) = (n > 0) ? static_cast<unsigned char>(s[0]) : -1;
}

static void read_char_lit(void* p, void* out_first, void* out_len, f2c_len_t n) {
    const char* s = static_cast<const char*>(p);
    *static_cast<int*>(out_first) = (n > 0) ? static_cast<unsigned char>(s[0]) : -1;
    *static_cast<int*>(out_len) = static_cast<int>(n);
}

static void inspect_intent_out(void* p, void* was_unalloc) {
    auto* sp = static_cast<scalar_ptr<int>*>(p);
    *static_cast<int*>(was_unalloc) = (*sp == nullptr) ? 1 : 0;
}

int main() {
    int target_a = 11;
    int target_b = 22;

    // 1. Bare void* forwards pointer value directly.
    void* p = &target_a;
    void* seen = nullptr;
    abi_call(&take_ptr_by_value, p, abi_ref(seen));
    CHECK(seen == static_cast<void*>(&target_a));

    // 2. f2c::abi_ref(p) passes &p so callee mutates caller's void*.
    abi_call(&swap_ptr_by_ref, abi_ref(p), static_cast<void*>(&target_b));
    CHECK(p == static_cast<void*>(&target_b));

    // 2b. Prvalue void* wrapped in f2c::abi_ref yields non-null slot pointing to null.
    int present_prval = 0;
    abi_call(&read_opt_slot, abi_ref(static_cast<void*>(nullptr)), abi_ref(present_prval));
    CHECK_EQ(present_prval, 1);

    // 3. Bare nullptr passes null ABI slot (absent OPTIONAL).
    int present = 1;
    abi_call(&read_opt_slot, nullptr, abi_ref(present));
    CHECK_EQ(present, 0);

    // 4a. const char* decays to character buffer rather than &ptr.
    const char* msg = "Hello";
    int first = 0;
    abi_call(&read_char_buf, msg, abi_ref(first), static_cast<f2c_len_t>(std::strlen(msg)));
    CHECK_EQ(first, static_cast<int>('H'));

    // 4b. String literal decays to character buffer and supplies hidden length.
    int lit_first = 0;
    int lit_len = 0;
    abi_call(&read_char_lit, "World", abi_ref(lit_first), abi_ref(lit_len));
    CHECK_EQ(lit_first, static_cast<int>('W'));
    CHECK_EQ(lit_len, 5);

    // 5. intent_out deallocates before forwarding.
    scalar_ptr<int> sp{};
    sp.resize_ptr();
    CHECK(sp != nullptr);
    int was_unalloc = 0;
    abi_call(&inspect_intent_out, intent_out(sp), abi_ref(was_unalloc));
    CHECK_EQ(was_unalloc, 1);

    return rt_check::done();
}
