// Runtime probe for E1: consecutive successful fast-path formatted WRITEs
// with IOSTAT= must assign 0 on every write, while real write errors (e.g.
// read-only unit) must still report a non-zero IOSTAT without being
// overwritten by 0.
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>

#include "runtime/common.h"
#include "check.h"

namespace {

void test_consecutive_fast_append_iostat_zero() {
    const int u = 41;
    f2c_i4 ios = -1;
    f2c::open(u)
        .status("SCRATCH")
        .form("FORMATTED")
        .access("SEQUENTIAL")
        .iostat(ios)
        .exec();
    CHECK_EQ(ios, 0);

    for (int i = 0; i < 4; ++i) {
        f2c_i4 wios = 99;
        f2c::write(u, "(A)").iostat(wios), f2c::fstring_view("ABC", 3);
        CHECK_EQ(wios, 0);
    }

#if !defined(F2C_MIXED_BUILD)
    // Fast-append position cache must remain active (no regression to
    // per-statement fflush/ftell).
    CHECK(f2c::units().get_info(u).fmt_append_pos == 16);
#endif

    f2c::rewind(u);
    for (int i = 0; i < 4; ++i) {
        f2c::fstring<8> line;
        f2c_i4 rios = 99;
        f2c::read(u, "(A)").iostat(rios), line;
        CHECK_EQ(rios, 0);
        CHECK(std::memcmp(line.data(), "ABC", 3) == 0);
    }
    f2c::close(u);
}

void test_readonly_write_error_not_clobbered() {
    const std::string path =
        "/tmp/f2c_e1_ro_" + std::to_string(::getpid()) + ".dat";
    ::unlink(path.c_str());

    const int u = 42;
    f2c::open(u).file(path.c_str()).status("REPLACE").form("FORMATTED").exec();
    f2c::write(u, "(A)"), f2c::fstring_view("KEEP", 4);
    f2c::close(u);

    f2c_i4 ios = -1;
    f2c::open(u)
        .file(path.c_str())
        .status("OLD")
        .form("FORMATTED")
        .action("READ")
        .iostat(ios)
        .exec();
    CHECK_EQ(ios, 0);

    f2c_i4 wios = 0;
    f2c::write(u, "(A)").iostat(wios), f2c::fstring_view("FAIL", 4);
    CHECK(wios != 0);

    f2c::close(u);
    ::unlink(path.c_str());
}

}  // namespace

int main() {
    test_consecutive_fast_append_iostat_zero();
    test_readonly_write_error_not_clobbered();
    return rt_check::done();
}
