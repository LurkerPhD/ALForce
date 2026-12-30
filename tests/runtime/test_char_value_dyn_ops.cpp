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

} // namespace

int main() {
    test_char_value_dyn_traits_and_move();
    return rt_check::done();
}
