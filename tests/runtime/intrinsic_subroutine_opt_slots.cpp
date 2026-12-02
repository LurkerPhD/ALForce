#include "runtime/common.h"
#include "check.h"
#include <cstdlib>
#include <cstring>
#include <string>

int main() {
    // 1. date_and_time_opt with only DATE and TIME present (VALUES absent)
    {
        f2c::fstring<8> d;
        f2c::fstring<10> t;
        f2c::date_and_time(
            f2c::make_char_out_slot(d),
            f2c::make_char_out_slot(t),
            f2c::absent_char_out(),
            static_cast<f2c_i4*>(nullptr));
        CHECK(d.to_string().size() == 8);
        CHECK(t.to_string().size() == 10);
        CHECK(t.data()[6] == '.');
    }

    // 2. get_environment_variable: absent VALUE returns length & status=0, then fortran_char receives value
    {
        setenv("F2C_OPT_SLOT_TEST", "alpha_beta", 1);
        unsetenv("F2C_OPT_SLOT_UNSET");
        f2c_i4 len = -1;
        f2c_i4 stat = -1;
        f2c::get_environment_variable(
            "F2C_OPT_SLOT_TEST",
            f2c::absent_char_out(),
            &len,
            &stat);
        CHECK(len == 10);
        CHECK(stat == 0);

        f2c::fortran_char val;
        val.resize(static_cast<size_t>(len));
        f2c::get_environment_variable(
            "F2C_OPT_SLOT_TEST",
            f2c::make_char_out_slot(val),
            static_cast<f2c_i4*>(nullptr),
            &stat);
        CHECK(stat == 0);
        CHECK(std::string(val.data(), val.len()) == "alpha_beta");

        // trim_name = false preserves trailing space lookup (not set -> status=1)
        f2c_l4 no_trim = 0;
        f2c::get_environment_variable(
            "F2C_OPT_SLOT_TEST ",
            f2c::absent_char_out(),
            &len,
            &stat,
            &no_trim);
        CHECK(stat == 1);
        CHECK(len == 0);
    }

    // 3. get_command_argument: absent VALUE queries length of argv[0], fortran_char receives truncated & full
    {
        const char* argv_sim[] = {"prog_name_test", "arg1"};
        f2c::_f2c_argc = 2;
        f2c::_f2c_argv = const_cast<char**>(argv_sim);
        f2c_i4 len = -1;
        f2c_i4 stat = -1;
        f2c::get_command_argument(
            f2c_i4(0),
            f2c::absent_char_out(),
            &len,
            &stat);
        CHECK(stat == 0);
        CHECK(len == 14);

        f2c::fortran_char arg;
        arg.resize(static_cast<size_t>(len));
        f2c::get_command_argument(
            f2c_i4(0),
            f2c::make_char_out_slot(arg),
            static_cast<f2c_i4*>(nullptr),
            &stat);
        CHECK(stat == 0);
        CHECK(std::string(arg.data(), arg.len()) == "prog_name_test");

        f2c::fstring<4> short_buf;
        f2c::get_command_argument(
            f2c_i4(0),
            f2c::make_char_out_slot(short_buf),
            &len,
            &stat);
        CHECK(stat == -1);
        CHECK(len == 14);
        CHECK(short_buf.to_string() == "prog");
    }

    return 0;
}
