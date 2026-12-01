#include "runtime/common.h"
#include "check.h"
#include <cstdlib>
#include <cstring>
#include <string>

int main() {
    setenv("F2C_TEST_GETENV_VAR", "hello_world", 1);
    unsetenv("F2C_TEST_GETENV_UNSET");

    // 1. (const char*, lvalue fstring_view): blank-padded to capacity
    {
        char buf[16];
        std::memset(buf, 'Z', sizeof(buf));
        f2c::fstring_view v(buf, sizeof(buf));
        f2c::getenv("F2C_TEST_GETENV_VAR", v);
        CHECK(std::string(buf, sizeof(buf)) == "hello_world     ");
    }

    // 2. (const char*, prvalue fstring_view) + truncation when capacity < value
    {
        char buf[5];
        std::memset(buf, 'Z', sizeof(buf));
        auto make_view = [&]() { return f2c::fstring_view(buf, sizeof(buf)); };
        f2c::getenv("F2C_TEST_GETENV_VAR", make_view());
        CHECK(std::string(buf, sizeof(buf)) == "hello");
    }

    // 3. Trailing blanks in name (const char* and fstring<32>) + unset var
    {
        char buf[16];
        std::memset(buf, 'Z', sizeof(buf));
        f2c::getenv("F2C_TEST_GETENV_VAR   ", f2c::fstring_view(buf, sizeof(buf)));
        CHECK(std::string(buf, sizeof(buf)) == "hello_world     ");

        f2c::fstring<32> fname;
        fname = "F2C_TEST_GETENV_VAR";
        std::memset(buf, 'Z', sizeof(buf));
        f2c::getenv(fname, f2c::fstring_view(buf, sizeof(buf)));
        CHECK(std::string(buf, sizeof(buf)) == "hello_world     ");

        f2c::getenv("F2C_TEST_GETENV_UNSET", f2c::fstring_view(buf, sizeof(buf)));
        CHECK(std::string(buf, sizeof(buf)) == "                ");
    }

    // 4. (fstring_view, fstring<N>&) and (const char*, fstring<N>&)
    {
        f2c::fstring<16> out;
        out = "ZZZZZZZZZZZZZZZZ";
        const char* raw_name = "F2C_TEST_GETENV_VAR   ";
        f2c::fstring_view name_view(raw_name, 22);
        f2c::getenv(name_view, out);
        CHECK(std::string(out.data(), 16) == "hello_world     ");

        out = "ZZZZZZZZZZZZZZZZ";
        f2c::getenv("F2C_TEST_GETENV_VAR", out);
        CHECK(std::string(out.data(), 16) == "hello_world     ");
    }

    unsetenv("F2C_TEST_GETENV_VAR");
    return rt_check::done();
}
