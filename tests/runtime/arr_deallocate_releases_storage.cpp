// Runtime contract probe: f2c::arr::deallocate() must release backing heap
// storage and clear allocation state (F2018 9.7.3.3), without breaking the
// shrink pointer-stability contract of arr::resize().
#include "runtime/common.h"
#include "check.h"

int main() {
    // 1. Heap-backed arithmetic arr (_small_buffer): deallocate frees heap and
    //    clears capacity / _is_allocated(), allowing re-ALLOCATE with STAT=.
    {
        f2c::arr<f2c_r8, 1> a;
        CHECK(!a._is_allocated());
        CHECK_EQ(a.deallocate(), 1);

        CHECK_EQ(a.resize(256), 0);
        CHECK(a._is_allocated());
        CHECK(a._data.capacity() >= 256u);

        CHECK_EQ(a.deallocate(), 0);
        CHECK_EQ(a.size(), 0);
        CHECK_EQ(a._data.capacity(), 0u);
        CHECK(!a._is_allocated());
        CHECK_EQ(a.deallocate(), 1);

        {
            f2c::alloc_stat_scope _stat_guard(true);
            CHECK_EQ(a.resize(64), 0);
        }
        CHECK(a._is_allocated());
        CHECK_EQ(a.size(), 64);
    }

    // 2. Inline-backed arithmetic arr (_small_buffer, <= K): deallocate clears
    //    allocation state and capacity so STAT= re-allocation succeeds.
    {
        f2c::arr<f2c_i4, 1> s;
        CHECK_EQ(s.resize(8), 0);
        CHECK(s._is_allocated());
        CHECK_EQ(s.deallocate(), 0);
        CHECK_EQ(s._data.capacity(), 0u);
        CHECK(!s._is_allocated());
        CHECK_EQ(s.deallocate(), 1);
        {
            f2c::alloc_stat_scope _stat_guard(true);
            CHECK_EQ(s.resize(4), 0);
        }
        CHECK_EQ(s.size(), 4);
    }

    // 3. Bool arr (_bool_buffer): deallocate releases heap buffer and resets capacity.
    {
        f2c::arr<bool, 1> b;
        CHECK_EQ(b.resize(128), 0);
        CHECK(b._is_allocated());
        CHECK(b._data.capacity() >= 128u);
        CHECK_EQ(b.deallocate(), 0);
        CHECK_EQ(b._data.capacity(), 0u);
        CHECK(!b._is_allocated());
        CHECK_EQ(b.deallocate(), 1);
    }

    // 4. Non-trivially-copyable arr (std::vector storage): deallocate releases capacity.
    {
        f2c::arr<f2c::fstring_dyn, 1> cs;
        CHECK_EQ(cs.resize(64), 0);
        CHECK(cs._is_allocated());
        CHECK(cs._data.capacity() >= 64u);
        CHECK_EQ(cs.deallocate(), 0);
        CHECK_EQ(cs._data.capacity(), 0u);
        CHECK(!cs._is_allocated());
        CHECK_EQ(cs.deallocate(), 1);
    }

    return rt_check::done();
}
