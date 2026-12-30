// Regression test for unformatted WRITE / READ with implied-DO and array views
// yielding f2c::common_ref<T> (farrs_view, alias_view, dyn_view).
//
// Provenance: NASTRAN T01-23-1A (mis/dumod5.cpp:5461, mis/outpt5.cpp:565)
//   f2c::write(tape).unformatted(), i, jb, je,
//       f2c::ido(jb, je, [&](f2c_i4 j){ return z(j + half); });
// where z is farrs_view<f2c_r4, 1, 1> / alias_view<f2c_r4, 1>.  z(j) returns
// f2c::common_ref<f2c_r4> (sizeof == 8).  write_builder::operator,(implied_do)
// called _unf_append_bytes(&val, sizeof(common_ref<f2c_r4>)), which took
// float* via common_ref::operator& and copied 8 bytes per 4-byte float,
// doubling the payload and corrupting INP1/INP2 (237 diffs on T01-23-1A).

#undef NDEBUG
#include <cassert>
#include <cmath>
#include <cstdio>
#include <iostream>
#include <string>

#include "runtime/common.h"

namespace {

void test_unformatted_ido_and_whole_views() {
    const char* path = "test_unf_ido_cr.bin";
    std::remove(path);

    f2c_r4 raw_f[8] = {1.5f, -2.25f, 3.75f, 4.0f, -5.5f, 6.25f, 7.0f, -8.5f};
    f2c_i4 raw_i[6] = {10, 20, 30, 40, 50, 60};
    f2c::fstring<3> raw_s[3] = {"AB1", "AB2", "AB3"};

    // farrs_view<f2c_r4> (NASTRAN COMMON /zzzzzz/ z(1))
    f2c::array<f2c_r4, 1, f2c::ext<8, 1>> zv(raw_f);
    // alias_view<f2c_r4> (NASTRAN EQUIVALENCE rz(1))
    auto rzv = f2c::alias_arr<f2c_r4, 1>(zv, std::array<int, 1>{8});
    // dyn_view<f2c_i4> (F77 dummy view)
    auto iv = f2c::view<f2c_i4>(raw_i, 6);

    f2c::open(41).file(path).status("REPLACE").form("UNFORMATTED");
    // Record 1: scalar header + implied-DO over farrs_view<f2c_r4> (4 floats = 16B)
    f2c_i4 hdr_i = 1, hdr_jb = 2, hdr_je = 5;
    f2c::write(41).unformatted(), hdr_i, hdr_jb, hdr_je,
        f2c::ido(hdr_jb, hdr_je, [&](f2c_i4 j) { return zv(j); });
    // Record 2: implied-DO over alias_view<f2c_r4> (3 floats = 12B)
    f2c::write(41).unformatted(),
        f2c::ido(1, 3, [&](f2c_i4 j) { return rzv(j + 4); });
    // Record 3: implied-DO over dyn_view<f2c_i4> (4 ints = 16B)
    f2c::write(41).unformatted(),
        f2c::ido(2, 5, [&](f2c_i4 j) { return iv(j); });
    // Record 4: implied-DO over fstring_view (3 * 3 bytes = 9B, NOT 3 * sizeof(fstring_view))
    f2c::write(41).unformatted(),
        f2c::ido(1, 3, [&](f2c_i4 j) { return f2c::fstring_view(raw_s[j - 1].data(), 3); });
    // Record 5: whole farrs_view + whole dyn_view (8*4 + 6*4 = 56B)
    f2c::write(41).unformatted(), zv, iv;
    f2c::close(41);

    // Verify exact Fortran sequential unformatted record marker lengths on disk
    FILE* fp = std::fopen(path, "rb");
    assert(fp != nullptr);
    auto read_u32 = [&]() -> uint32_t {
        uint32_t v = 0;
        assert(std::fread(&v, 4, 1, fp) == 1);
        return v;
    };
    const uint32_t r1_len = read_u32();
    assert(r1_len == 3 * 4 + 4 * 4);  // 28 bytes (NOT 3*4 + 4*8 = 44!)
    assert(std::fseek(fp, r1_len, SEEK_CUR) == 0);
    assert(read_u32() == r1_len);

    const uint32_t r2_len = read_u32();
    assert(r2_len == 3 * 4);  // 12 bytes
    assert(std::fseek(fp, r2_len, SEEK_CUR) == 0);
    assert(read_u32() == r2_len);

    const uint32_t r3_len = read_u32();
    assert(r3_len == 4 * 4);  // 16 bytes
    assert(std::fseek(fp, r3_len, SEEK_CUR) == 0);
    assert(read_u32() == r3_len);

    const uint32_t r4_len = read_u32();
    assert(r4_len == 9);  // 3 * 3 bytes
    assert(std::fseek(fp, r4_len, SEEK_CUR) == 0);
    assert(read_u32() == r4_len);

    const uint32_t r5_len = read_u32();
    assert(r5_len == 8 * 4 + 6 * 4);  // 56 bytes
    assert(std::fseek(fp, r5_len, SEEK_CUR) == 0);
    assert(read_u32() == r5_len);
    std::fclose(fp);

    // Round-trip unformatted READ via implied-DO & whole views
    f2c_r4 out_f[8] = {};
    f2c_i4 out_i[6] = {};
    f2c::array<f2c_r4, 1, f2c::ext<8, 1>> oz(out_f);
    auto orz = f2c::alias_arr<f2c_r4, 1>(oz, std::array<int, 1>{8});
    auto oi = f2c::view<f2c_i4>(out_i, 6);

    f2c_i4 ri = 0, rjb = 0, rje = 0;
    f2c::open(41).file(path).status("OLD").form("UNFORMATTED");
    f2c::read(41).unformatted(), ri, rjb, rje,
        f2c::ido(2, 5, [&](f2c_i4 j) -> decltype(auto) { return oz(j); });
    assert(ri == 1 && rjb == 2 && rje == 5);
    for (int k = 2; k <= 5; ++k) {
        assert(std::fabs(out_f[k - 1] - raw_f[k - 1]) < 1e-6f);
    }

    f2c::read(41).unformatted(),
        f2c::ido(1, 3, [&](f2c_i4 j) -> decltype(auto) { return orz(j + 4); });
    for (int k = 5; k <= 7; ++k) {
        assert(std::fabs(out_f[k - 1] - raw_f[k - 1]) < 1e-6f);
    }

    f2c::read(41).unformatted(),
        f2c::ido(2, 5, [&](f2c_i4 j) -> decltype(auto) { return oi(j); });
    for (int k = 2; k <= 5; ++k) {
        assert(out_i[k - 1] == raw_i[k - 1]);
    }

    f2c::fstring<3> s1, s2, s3;
    f2c::read(41).unformatted(), s1, s2, s3;
    assert(std::string(s1.data(), 3) == "AB1");
    assert(std::string(s2.data(), 3) == "AB2");
    assert(std::string(s3.data(), 3) == "AB3");

    f2c_r4 out_f2[8] = {};
    f2c_i4 out_i2[6] = {};
    f2c::array<f2c_r4, 1, f2c::ext<8, 1>> oz2(out_f2);
    auto oi2 = f2c::view<f2c_i4>(out_i2, 6);
    f2c::read(41).unformatted(), oz2, oi2;
    for (int k = 0; k < 8; ++k) assert(std::fabs(out_f2[k] - raw_f[k]) < 1e-6f);
    for (int k = 0; k < 6; ++k) assert(out_i2[k] == raw_i[k]);

    f2c::close(41);
    std::remove(path);
}

}  // namespace

int main() {
    test_unformatted_ido_and_whole_views();
    std::cout << "test_unformatted_ido_common_ref: PASS\n";
    return 0;
}
