// Regression test for f2c::char_value(fstring_dyn&&) (_char_value_dyn)
// participating in +, ==, !=, <, <=, >, >= with std::string, const char*,
// fstring<N>, fstring_view, fstring_dyn, substr_proxy, common_ref<fstring<N>>,
// and itself — while preserving O(1) move construction and unambiguous ternary
// resolution with std::string.
//
// Directly reproduces dftbplus src/dftbp/common/filesystem.cpp:210:
//   std::string(", '") + f2c::char_value([&]() -> f2c::fstring_dyn { ... }()) + std::string("'")
#include <string>
#include <type_traits>
#include <utility>

#include "runtime/common.h"
#include "runtime/fortran_string.h"
#include "runtime/io.h"
#include "check.h"

namespace {

using namespace f2c;

void test_char_value_dyn_traits_and_move() {
    using CVD = decltype(f2c::char_value(f2c::fstring_dyn("hello")));

    // Must be registered as an f2c CHARACTER scalar so binary ops (+, ==, ...)
    // participate via ADL in namespace f2c.
    CHECK((f2c::is_f2c_char_scalar_v<CVD>));
    CHECK((f2c::is_f2c_char_binary_op_v<std::string, CVD>));
    CHECK((f2c::is_f2c_char_binary_op_v<CVD, std::string>));
    CHECK((f2c::is_f2c_char_binary_op_v<CVD, const char*>));
    CHECK((f2c::is_f2c_char_binary_op_v<CVD, CVD>));

    // O(1) move construction steals heap pointer (long string bypasses SSO)
    std::string long_txt(128, 'A');
    f2c::fstring_dyn src(long_txt);
    const char* orig_ptr = src.data();
    f2c::fstring_dyn moved(f2c::char_value(std::move(src)));
    CHECK(moved.data() == orig_ptr);
    CHECK_EQ(moved.len(), static_cast<size_t>(128));

    // Unambiguous ternary with std::string in both branch orders
    bool flag = true;
    std::string t1 = flag ? f2c::char_value(f2c::fstring_dyn("YES")) : std::string("NO");
    std::string t2 = !flag ? std::string("NO") : f2c::char_value(f2c::fstring_dyn("YES"));
    CHECK_EQ(t1, std::string("YES"));
    CHECK_EQ(t2, std::string("YES"));
}

void test_char_value_dyn_binary_ops_and_io() {
    // 1. Exact dftbplus src/dftbp/common/filesystem.cpp:210 pattern
    std::string msg = std::string(", '")
        + f2c::char_value([&]() -> f2c::fstring_dyn { return f2c::fstring_dyn("foo/bar"); }())
        + std::string("'");
    CHECK_EQ(msg, std::string(", 'foo/bar'"));

    // 2. Concatenation (+) in both operand orders across all CHARACTER scalar types
    const char* cptr = "CC";
    f2c::fstring<4> fs4("FS4 ");
    f2c::fstring_view fsv(fs4.data(), 4);
    f2c::fstring_dyn fsd("DYN");
    auto sub = fs4({1, 3});
    f2c::fstring<4> cr_raw("CREF");
    auto cr = f2c::alias<f2c::fstring<4>>(cr_raw);

    CHECK_EQ(std::string("A") + f2c::char_value(f2c::fstring_dyn("B")), std::string("AB"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("A")) + std::string("B"), std::string("AB"));
    CHECK_EQ(cptr + f2c::char_value(f2c::fstring_dyn("DD")), std::string("CCDD"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("DD")) + cptr, std::string("DDCC"));
    CHECK_EQ("LIT" + f2c::char_value(f2c::fstring_dyn("1")), std::string("LIT1"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("1")) + "LIT", std::string("1LIT"));
    CHECK_EQ(fs4 + f2c::char_value(f2c::fstring_dyn("X")), std::string("FS4 X"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("X")) + fs4, std::string("XFS4 "));
    CHECK_EQ(fsv + f2c::char_value(f2c::fstring_dyn("Y")), std::string("FS4 Y"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("Y")) + fsv, std::string("YFS4 "));
    CHECK_EQ(fsd + f2c::char_value(f2c::fstring_dyn("2")), std::string("DYN2"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("2")) + fsd, std::string("2DYN"));
    CHECK_EQ(sub + f2c::char_value(f2c::fstring_dyn("Z")), std::string("FS4Z"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("Z")) + sub, std::string("ZFS4"));
    CHECK_EQ(cr + f2c::char_value(f2c::fstring_dyn("!")), std::string("CREF!"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("!")) + cr, std::string("!CREF"));
    CHECK_EQ(f2c::char_value(f2c::fstring_dyn("P")) + f2c::char_value(f2c::fstring_dyn("Q")),
             std::string("PQ"));

    // 3. Space-padded Fortran comparisons (==, !=, <, <=, >, >=) across all types
    CHECK(f2c::char_value(f2c::fstring_dyn("ABC  ")) == std::string("ABC"));
    CHECK(std::string("ABC") == f2c::char_value(f2c::fstring_dyn("ABC  ")));
    CHECK(f2c::char_value(f2c::fstring_dyn("ABC")) != std::string("ABD"));
    CHECK(f2c::char_value(f2c::fstring_dyn("ABC")) < std::string("ABD"));
    CHECK(f2c::char_value(f2c::fstring_dyn("ABC  ")) <= std::string("ABC"));
    CHECK(f2c::char_value(f2c::fstring_dyn("ABD")) > std::string("ABC"));
    CHECK(f2c::char_value(f2c::fstring_dyn("ABC")) >= std::string("ABC  "));

    CHECK(f2c::char_value(f2c::fstring_dyn("FS4")) == fs4);
    CHECK(fs4 == f2c::char_value(f2c::fstring_dyn("FS4  ")));
    CHECK(f2c::char_value(f2c::fstring_dyn("FS4")) == fsv);
    CHECK(fsv == f2c::char_value(f2c::fstring_dyn("FS4  ")));
    CHECK(f2c::char_value(f2c::fstring_dyn("DYN  ")) == fsd);
    CHECK(fsd == f2c::char_value(f2c::fstring_dyn("DYN")));
    CHECK(f2c::char_value(f2c::fstring_dyn("FS4 ")) == sub);
    CHECK(sub == f2c::char_value(f2c::fstring_dyn("FS4")));
    CHECK(f2c::char_value(f2c::fstring_dyn("CREF  ")) == cr);
    CHECK(cr == f2c::char_value(f2c::fstring_dyn("CREF")));
    CHECK(f2c::char_value(f2c::fstring_dyn("HI")) == "HI   ");
    CHECK("HI   " == f2c::char_value(f2c::fstring_dyn("HI")));
    CHECK(f2c::char_value(f2c::fstring_dyn("CC  ")) == cptr);
    CHECK(cptr == f2c::char_value(f2c::fstring_dyn("CC")));
    CHECK(f2c::char_value(f2c::fstring_dyn("AA")) == f2c::char_value(f2c::fstring_dyn("AA  ")));
    CHECK(f2c::char_value(f2c::fstring_dyn("AA")) < f2c::char_value(f2c::fstring_dyn("AB")));
    CHECK(f2c::char_value(f2c::fstring_dyn("AB")) > f2c::char_value(f2c::fstring_dyn("AA")));
    CHECK(f2c::char_value(f2c::fstring_dyn("AA")) <= f2c::char_value(f2c::fstring_dyn("AA ")));
    CHECK(f2c::char_value(f2c::fstring_dyn("AA ")) >= f2c::char_value(f2c::fstring_dyn("AA")));

    // 4. len / trim / inquire_file on char_value(fstring_dyn&&)
    CHECK_EQ(f2c::len(f2c::char_value(f2c::fstring_dyn("12345"))), 5);
    CHECK_EQ(f2c::trim(f2c::char_value(f2c::fstring_dyn("abc   "))), std::string("abc"));
    f2c_l4 exists(1);
    f2c::inquire_file(f2c::char_value(f2c::fstring_dyn("/tmp/nonexistent_f2c_cvd_xyz"))).exist(exists);
    CHECK(!static_cast<bool>(exists));
}

} // namespace

int main() {
    test_char_value_dyn_traits_and_move();
    test_char_value_dyn_binary_ops_and_io();
    return rt_check::done();
}
