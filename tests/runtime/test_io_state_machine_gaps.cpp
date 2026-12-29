// Runtime probe for W2-M2 / W3 reproduced I/O state-machine gaps (#2-#6):
//   - Bug #2: REWIND / BACKSPACE / OPEN(POSITION='APPEND') clear nonadv_pending
//   - Bug #3: advancing READ after nonadv READ resumes & clears nonadv_pending
//   - Bug #4: ENDFILE & REWIND finalize open records & invalidate position cache
//   - Bug #5: _nonadv_cursor >= 0 (Tn ADVANCE='NO') decoupled from fast append
//   - Bug #6: CLOSE resets all lifecycle fields; STREAM EOF does not set
//             eof_read_pending; literal_write_tag respects fast-append guard
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>

#include "runtime/common.h"
#include "check.h"

namespace {

void test_nonadv_read_reposition_and_advance() {
    // nonadv READ -> REWIND -> nonadv READ
    {
        const int u = 61;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEF", 6);
        f2c::write(u, "(A)"), f2c::fstring_view("123456", 6);
        f2c::rewind(u);
        f2c::fstring<2> s1, s2;
        f2c_i4 ios = 0;
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s1;
        CHECK_EQ(ios, 0);
        CHECK(std::memcmp(s1.data(), "AB", 2) == 0);
        CHECK(f2c::units().get_info(u).nonadv_pending);
        f2c::rewind(u);
        CHECK(!f2c::units().get_info(u).nonadv_pending);
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s2;
        CHECK_EQ(ios, 0);
        CHECK(std::memcmp(s2.data(), "AB", 2) == 0);
        f2c::close(u);
    }

    // nonadv READ -> BACKSPACE -> nonadv READ
    {
        const int u = 62;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEF", 6);
        f2c::write(u, "(A)"), f2c::fstring_view("123456", 6);
        f2c::rewind(u);
        f2c::fstring<2> s1, s2;
        f2c_i4 ios = 0;
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s1;
        CHECK(std::memcmp(s1.data(), "AB", 2) == 0);
        f2c::backspace(u);
        CHECK(!f2c::units().get_info(u).nonadv_pending);
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s2;
        CHECK_EQ(ios, 0);
        CHECK(std::memcmp(s2.data(), "AB", 2) == 0);
        f2c::close(u);
    }

    // nonadv READ -> advancing READ -> nonadv READ
    {
        const int u = 63;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEF", 6);
        f2c::write(u, "(A)"), f2c::fstring_view("123456", 6);
        f2c::rewind(u);
        f2c::fstring<2> s1, s2, s3;
        f2c_i4 ios = 0;
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s1;
        f2c::read(u, "(A2)").iostat(ios), s2;
        CHECK(!f2c::units().get_info(u).nonadv_pending);
        f2c::read(u, "(A2)").advance("NO").iostat(ios), s3;
        CHECK(std::memcmp(s1.data(), "AB", 2) == 0);
        CHECK(std::memcmp(s2.data(), "CD", 2) == 0);
        CHECK(std::memcmp(s3.data(), "12", 2) == 0);
        f2c::close(u);
    }

    // nonadv READ -> OPEN(POSITION='APPEND') clears nonadv_pending
    {
        const int u = 64;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEF", 6);
        f2c::rewind(u);
        f2c::fstring<2> s1;
        f2c::read(u, "(A2)").advance("NO"), s1;
        CHECK(f2c::units().get_info(u).nonadv_pending);
        f2c::open(u).position("APPEND").exec();
        CHECK(!f2c::units().get_info(u).nonadv_pending);
        f2c::close(u);
    }
}

void test_endfile_and_nonadv_write_reposition() {
    // WRITE -> ENDFILE invalidates fmt_append_pos and seq_trunc_end
    {
        const int u = 65;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("LINE1", 5);
        f2c::write(u, "(A)"), f2c::fstring_view("LINE2", 5);
        f2c::endfile(u);
        const auto& ui = f2c::units().get_info(u);
        CHECK_EQ(ui.fmt_append_pos, -1L);
        CHECK_EQ(ui.seq_trunc_end, -1L);
        CHECK(!ui.record_open);
        f2c::close(u);
    }

    // ADVANCE='NO' WRITE -> REWIND finalizes record_open
    {
        const int u = 66;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)").advance("NO"), f2c::fstring_view("HELLO", 5);
        CHECK(f2c::units().get_info(u).record_open);
        f2c::rewind(u);
        CHECK(!f2c::units().get_info(u).record_open);
        f2c::fstring<8> got;
        f2c_i4 ios = 0;
        f2c::read(u, "(A)").iostat(ios), got;
        CHECK_EQ(ios, 0);
        CHECK(std::memcmp(got.data(), "HELLO", 5) == 0);
        f2c::close(u);
    }
}

void test_nonadv_tn_decoupled_from_fast_append() {
    // Verify Tn ADVANCE='NO' produces "abcdefxxx" even when fast append is
    // disabled (e.g. unit has a registered Fortran connection or MIXED_BUILD).
    const int u = 67;
    f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
    // Simulate a unit where fast append is disallowed (same condition as
    // F2C_MIXED_BUILD / dual-registered connection).
    auto& ui = f2c::units().get_info(u);
    const bool prev_reg = ui.registered_with_fortran;
    ui.registered_with_fortran = true;
    f2c::write(u, "(a,t1,a)").advance("NO"),
        f2c::fstring_view("xxxxxxxxx", 9), f2c::fstring_view("abc", 3);
    f2c::write(u, "(a)"), f2c::fstring_view("def", 3);
    ui.registered_with_fortran = prev_reg;

    f2c::rewind(u);
    f2c::fstring<16> line;
    f2c_i4 ios = 0;
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK_EQ(ios, 0);
    CHECK(std::memcmp(line.data(), "abcdefxxx", 9) == 0);
    f2c::close(u);
}

void test_lifecycle_reset_and_stream_eof_guard() {
    // CLOSE must reset all lifecycle fields including nonadv_pending,
    // fmt_append_pos, seq_trunc_end, unformatted_rec_end, sep_pending.
    {
        const int u = 68;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEF", 6);
        f2c::write(u, "(A)"), f2c::fstring_view("123456", 6);
        f2c::rewind(u);
        f2c::fstring<2> s1;
        f2c::read(u, "(A2)").advance("NO"), s1;
        CHECK(f2c::units().get_info(u).nonadv_pending);
        f2c::close(u);
        const auto& ui = f2c::units().get_info(u);
        CHECK(!ui.nonadv_pending);
        CHECK_EQ(ui.fmt_append_pos, -1L);
        CHECK_EQ(ui.seq_trunc_end, -1L);
        CHECK_EQ(ui.unformatted_rec_end, -1L);
        CHECK(!ui.sep_pending);
        CHECK(!ui.record_open);
    }

    // STREAM read past EOF must NOT set eof_read_pending (sequential-only)
    {
        const int u = 69;
        f2c::open(u)
            .status("SCRATCH")
            .form("UNFORMATTED")
            .access("STREAM")
            .exec();
        f2c_i4 v = 42;
        f2c::write(u).unformatted(), v;
        f2c::rewind(u);
        f2c_i4 r1 = 0, r2 = 0;
        f2c_i4 ios1 = 99, ios2 = 99;
        f2c::read(u).unformatted().iostat(ios1), r1;
        CHECK_EQ(ios1, 0);
        CHECK_EQ(r1, 42);
        f2c::read(u).unformatted().iostat(ios2), r2;
        CHECK(ios2 < 0);
        CHECK(!f2c::units().get_info(u).eof_read_pending);
        f2c::close(u);
    }
}

}  // namespace

int main() {
    test_nonadv_read_reposition_and_advance();
    test_endfile_and_nonadv_write_reposition();
    test_nonadv_tn_decoupled_from_fast_append();
    test_lifecycle_reset_and_stream_eof_guard();
    return rt_check::done();
}
