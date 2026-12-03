#include "runtime/common.h"
#include "check.h"
#include <cstring>
#include <string>

static std::string raw_view(const f2c::fstring_view& v) {
    return std::string(v.data(), v.capacity());
}

int main() {
    // 1. Prvalue fstring_view from fstrs_view(i): formatted write
    {
        f2c::fstring<14> buf[3];
        for (int i = 0; i < 3; ++i) buf[i] = "              ";
        f2c::fstrs_view char_pct(reinterpret_cast<char*>(buf), 14,
                                 {static_cast<ptrdiff_t>(3)},
                                 {static_cast<ptrdiff_t>(1)});
        f2c::sprintf(char_pct(2), "(I5,'%')"), 42;
        CHECK(raw_view(char_pct(1)) == "              ");
        CHECK(raw_view(char_pct(2)) == "   42%        ");
        CHECK(raw_view(char_pct(3)) == "              ");
    }

    // 2. Substring range write on prvalue fstring_view
    {
        char raw[12];
        std::memset(raw, 'X', sizeof(raw));
        auto make_view = [&]() { return f2c::fstring_view(raw, 12); };
        f2c::sprintf(make_view(), 2, 6, "(I5)"), 42;
        CHECK(std::string(raw, 12) == "X   42XXXXXX");
    }

    // 3. fstring_view format operand + prvalue fstring_view target
    {
        char raw[10];
        std::memset(raw, ' ', sizeof(raw));
        const char* fmt_s = "(I4)  ";
        f2c::fstring_view fmt_view(fmt_s, 6);
        auto make_view = [&]() { return f2c::fstring_view(raw, 10); };
        f2c::sprintf(make_view(), fmt_view), 7;
        CHECK(std::string(raw, 10) == "   7      ");

        // Substring range + fstring_view format + lvalue fstring_view target
        f2c::fstring_view lv(raw, 10);
        f2c::sprintf(lv, 7, 10, fmt_view), 9;
        CHECK(std::string(raw, 10) == "   7     9");
    }

    // 4. List-directed write + array format operand on prvalue fstring_view
    {
        char raw[16];
        std::memset(raw, ' ', sizeof(raw));
        auto make_view = [&]() { return f2c::fstring_view(raw, 16); };
        f2c::sprintf(make_view()), 99;
        CHECK(raw[0] == ' ' && std::string(raw, 16).find("99") != std::string::npos);

        f2c::arr<f2c::fstring<2>, 1> fmt_arr(2);
        fmt_arr(1) = "(I";
        fmt_arr(2) = "3)";
        std::memset(raw, ' ', sizeof(raw));
        f2c::sprintf(make_view(), fmt_arr), 5;
        CHECK(std::string(raw, 16) == "  5             ");
    }

    return rt_check::done();
}
