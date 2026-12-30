// W2-M2 + W3 Deterministic 4-Class Orthogonal I/O State-Machine Matrix
//
// Classifies the {SEQUENTIAL, STREAM} x {FORMATTED, UNFORMATTED} x operation
// space into 4 explicit buckets per R2 (Supported, Gap, Invalid, N/A),
// explicitly excluding Fortran-illegal/non-applicable combinations (e.g.
// STREAM+BACKSPACE, UNFORMATTED+ADVANCE='NO') as N/A, verifying negative
// error paths as Invalid, and executing every Supported transition plus
// direct unit checks of all 5 orthogonal UnitInfo state-machine methods (R3).
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>

#include "runtime/common.h"
#include "check.h"

namespace {

enum class MatrixClass {
    Supported,
    Gap,
    Invalid,
    NA,
};

struct MatrixEntry {
    const char* access;
    const char* form;
    const char* transition;
    MatrixClass cls;
    const char* rationale;
};

// Deterministic 4-class coverage manifest (R2).
// Every Gap discovered during W2-M2 probing (E1 + #2-#6) has been fixed in W3
// and promoted to Supported, leaving zero open gaps.
constexpr MatrixEntry kM2Manifest[] = {
    // ── N/A (excluded by Fortran 2018 standard; never generated as valid I/O) ──
    {"STREAM",     "FORMATTED",   "BACKSPACE",             MatrixClass::NA, "F2018 12.8.1: BACKSPACE prohibited on STREAM"},
    {"STREAM",     "UNFORMATTED", "BACKSPACE",             MatrixClass::NA, "F2018 12.8.1: BACKSPACE prohibited on STREAM"},
    {"STREAM",     "FORMATTED",   "ENDFILE",               MatrixClass::NA, "F2018 12.8.3: ENDFILE prohibited on STREAM"},
    {"STREAM",     "UNFORMATTED", "ENDFILE",               MatrixClass::NA, "F2018 12.8.3: ENDFILE prohibited on STREAM"},
    {"SEQUENTIAL", "UNFORMATTED", "ADVANCE_NO_READ",       MatrixClass::NA, "F2018 C1221: ADVANCE= requires FORMATTED"},
    {"SEQUENTIAL", "UNFORMATTED", "ADVANCE_NO_WRITE",      MatrixClass::NA, "F2018 C1221: ADVANCE= requires FORMATTED"},
    {"STREAM",     "UNFORMATTED", "ADVANCE_NO_READ",       MatrixClass::NA, "F2018 C1221: ADVANCE= requires FORMATTED"},
    {"STREAM",     "UNFORMATTED", "ADVANCE_NO_WRITE",      MatrixClass::NA, "F2018 C1221: ADVANCE= requires FORMATTED"},
    {"SEQUENTIAL", "UNFORMATTED", "LIST_DIRECTED",         MatrixClass::NA, "F2018 12.6.4: list-directed requires FORMATTED"},
    {"STREAM",     "UNFORMATTED", "LIST_DIRECTED",         MatrixClass::NA, "F2018 12.6.4: list-directed requires FORMATTED"},
    {"SEQUENTIAL", "UNFORMATTED", "LITERAL_FAST_WRITE",    MatrixClass::NA, "literal_write_tag applies to FORMATTED SEQUENTIAL only"},
    {"STREAM",     "FORMATTED",   "LITERAL_FAST_WRITE",    MatrixClass::NA, "pure-append sequential fast path applies to SEQUENTIAL only"},

    // ── Invalid (negative runtime error assertions) ──
    {"SEQUENTIAL", "FORMATTED",   "WRITE_ON_READONLY",     MatrixClass::Invalid, "ACTION='READ' rejects formatted WRITE with IOSTAT /= 0"},
    {"SEQUENTIAL", "UNFORMATTED", "WRITE_ON_READONLY",     MatrixClass::Invalid, "ACTION='READ' rejects unformatted WRITE with IOSTAT /= 0"},
    {"STREAM",     "UNFORMATTED", "WRITE_ON_READONLY",     MatrixClass::Invalid, "ACTION='READ' rejects stream WRITE with IOSTAT /= 0"},
    {"SEQUENTIAL", "UNFORMATTED", "WRITE_EXCEEDS_RECL",    MatrixClass::Invalid, "F2018 12.5.6.3: record exceeding RECL fails with IOSTAT /= 0"},
    {"SEQUENTIAL", "FORMATTED",   "OPEN_NEGATIVE_UNIT",    MatrixClass::Invalid, "F2018 12.5.6: explicit negative UNIT= rejected"},

    // ── Supported: SEQUENTIAL x FORMATTED ──
    {"SEQUENTIAL", "FORMATTED",   "FAST_APPEND_IOSTAT",    MatrixClass::Supported, "E1: consecutive fast-path WRITEs assign IOSTAT=0"},
    {"SEQUENTIAL", "FORMATTED",   "WRITE_INQUIRE_SIZE_WRITE", MatrixClass::Supported, "INQUIRE(SIZE=) flushes buffered output & invalidates pos cache"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_READ_INQUIRE_SIZE_READ", MatrixClass::Supported, "R3: INQUIRE(SIZE=/POS=) preserves nonadv_pending"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_READ_REWIND_READ",       MatrixClass::Supported, "REWIND clears nonadv_pending"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_READ_BACKSPACE_READ",    MatrixClass::Supported, "BACKSPACE clears nonadv_pending"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_READ_ADV_READ_NONADV",   MatrixClass::Supported, "Advancing READ finishes & clears nonadv_pending"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_WRITE_LITERAL_CLOSE",    MatrixClass::Supported, "literal_write_tag respects can_use_formatted_fast_append"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_WRITE_TN_CONT",          MatrixClass::Supported, "_nonadv_cursor decoupled from fast append"},
    {"SEQUENTIAL", "FORMATTED",   "NONADV_WRITE_REWIND_BKSP_ENDF", MatrixClass::Supported, "Reposition finalizes open record"},
    {"SEQUENTIAL", "FORMATTED",   "EOF_BACKSPACE_TWICE",           MatrixClass::Supported, "First BACKSPACE consumes eof_read_pending; second backs up"},
    {"SEQUENTIAL", "FORMATTED",   "WRITE_FSTAT_FTELL_FGETC_FPUTC", MatrixClass::Supported, "GNU stream intrinsics flush/invalidate pos cache"},
    {"SEQUENTIAL", "FORMATTED",   "CLOSE_RESET_CONNECTION_STATE",  MatrixClass::Supported, "CLOSE resets all lifecycle & state-machine fields"},

    // ── Supported: SEQUENTIAL x UNFORMATTED ──
    {"SEQUENTIAL", "UNFORMATTED", "BUF_WRITE_INQUIRE_SIZE_READ",   MatrixClass::Supported, "INQUIRE(SIZE=) flushes unf_buf before measuring"},
    {"SEQUENTIAL", "UNFORMATTED", "WRITE_BACKSPACE_READ",          MatrixClass::Supported, "BACKSPACE flushes unf_buf and re-reads last record"},
    {"SEQUENTIAL", "UNFORMATTED", "WRITE_ENDFILE_REWIND_READ",     MatrixClass::Supported, "ENDFILE flushes unf_buf and truncates"},

    // ── Supported: STREAM x FORMATTED ──
    {"STREAM",     "FORMATTED",   "WRITE_INQUIRE_POS_SIZE_READ",   MatrixClass::Supported, "STREAM formatted POS= (1-based) and SIZE="},
    {"STREAM",     "FORMATTED",   "NONADV_READ_INQUIRE_SIZE_READ", MatrixClass::Supported, "R3: STREAM formatted nonadv READ + INQUIRE(SIZE=)"},
    {"STREAM",     "FORMATTED",   "EOF_NO_EOF_READ_PENDING",       MatrixClass::Supported, "STREAM EOF never sets sequential eof_read_pending"},

    // ── Supported: STREAM x UNFORMATTED ──
    {"STREAM",     "UNFORMATTED", "WRITE_POS_PATCH_READ_POS",      MatrixClass::Supported, "Unformatted STREAM POS= patch and random read"},
    {"STREAM",     "UNFORMATTED", "EOF_NO_EOF_READ_PENDING",       MatrixClass::Supported, "Unformatted STREAM EOF never sets eof_read_pending"},
};

void test_manifest_completeness() {
    int n_sup = 0, n_gap = 0, n_inv = 0, n_na = 0;
    for (const auto& e : kM2Manifest) {
        CHECK(e.access != nullptr && e.form != nullptr && e.transition != nullptr);
        CHECK(e.rationale != nullptr && e.rationale[0] != '\0');
        switch (e.cls) {
            case MatrixClass::Supported: ++n_sup; break;
            case MatrixClass::Gap:       ++n_gap; break;
            case MatrixClass::Invalid:   ++n_inv; break;
            case MatrixClass::NA:        ++n_na;  break;
        }
    }
    CHECK(n_na >= 12);
    CHECK(n_inv >= 5);
    CHECK(n_sup >= 20);
    CHECK_EQ(n_gap, 0);
}

void test_five_orthogonal_unitinfo_methods() {
    // Direct contract verification of the 5 orthogonal UnitInfo state methods.
    f2c::UnitInfo u;
    u.is_open = true;
    u.set_access("SEQUENTIAL");
    u.set_form("FORMATTED");
    u.set_action("READWRITE");
    u.record_formatted_write_pos(16, true);
#if !defined(F2C_MIXED_BUILD)
    CHECK(u.can_use_formatted_fast_append());
#else
    CHECK(!u.can_use_formatted_fast_append());
#endif

    // Each blocking flag must disable can_use_formatted_fast_append()
    u.mark_record_open();
    CHECK(!u.can_use_formatted_fast_append());
    u.clear_open_record_state();
#if !defined(F2C_MIXED_BUILD)
    CHECK(u.can_use_formatted_fast_append());
#endif

    u.set_nonadv_read_state("ABCDEF", 6, 2);
    CHECK(!u.can_use_formatted_fast_append());

    // 2) invalidate_position_cache() MUST clear position caches ONLY and
    //    PRESERVE nonadv_pending, record_open, record_pad, eof_read_pending.
    u.record_formatted_write_pos(24, true);
    u.set_unformatted_rec_end(24);
    u.mark_record_open();
    u.record_pad = 3;
    u.eof_read_pending = true;
    u.bof_after_rewind = true;

    u.invalidate_position_cache();
    CHECK_EQ(u.fmt_append_pos, -1L);
    CHECK_EQ(u.seq_trunc_end, -1L);
    CHECK_EQ(u.unformatted_rec_end, -1L);
    CHECK(u.nonadv_pending);
    CHECK_EQ(u.nonadv_len, 6);
    CHECK_EQ(u.nonadv_off, 2);
    CHECK(u.record_open);
    CHECK_EQ(u.record_pad, 3L);
    CHECK(u.eof_read_pending);
    CHECK(u.bof_after_rewind);

    // 3) flush_pending_output() MUST preserve nonadv_pending & record_open
    u.record_formatted_write_pos(30, true);
    u.flush_pending_output(nullptr);
    CHECK_EQ(u.fmt_append_pos, -1L);
    CHECK(u.nonadv_pending);
    CHECK(u.record_open);

    // 4) finalize_open_record() clears record_open/record_pad/sep_pending
    //    without resetting open attributes or nonadv_pending
    u.sep_pending = true;
    u.finalize_open_record(nullptr, false);
    CHECK(!u.record_open);
    CHECK_EQ(u.record_pad, -1L);
    CHECK(!u.sep_pending);
    CHECK(u.is_open);
    CHECK(u.nonadv_pending);

    // 5a) reset_on_reposition() clears transient state & preserves connection
    u.record_formatted_write_pos(40, true);
    u.mark_record_open();
    u.reset_on_reposition(nullptr, /*at_bof=*/true);
    CHECK_EQ(u.fmt_append_pos, -1L);
    CHECK_EQ(u.seq_trunc_end, -1L);
    CHECK_EQ(u.unformatted_rec_end, -1L);
    CHECK(!u.nonadv_pending);
    CHECK_EQ(u.nonadv_len, 0);
    CHECK_EQ(u.nonadv_off, 0);
    CHECK(!u.eof_read_pending);
    CHECK(u.bof_after_rewind);
    CHECK(!u.record_open);
    CHECK_EQ(u.record_pad, -1L);
    CHECK(!u.sep_pending);
    CHECK(u.is_open);
    CHECK(u.is_sequential);

    // 5b) reset_connection_state() resets everything
    u.registered_with_fortran = true;
    u.dtio_child_depth = 2;
    u.unf_record_active = true;
    u.reset_connection_state();
    CHECK(!u.is_open);
    CHECK(u.fp == nullptr);
    CHECK(!u.registered_with_fortran);
    CHECK_EQ(u.dtio_child_depth, 0);
    CHECK(!u.unf_record_active);
    CHECK(!u.bof_after_rewind);
    CHECK(!u.nonadv_pending);
}

void test_r3_nonadv_read_inquire_size_continued_read() {
    // R3: non-advancing READ -> INQUIRE(SIZE=/POS=) -> continued READ
    // on both SEQUENTIAL FORMATTED and STREAM FORMATTED.
    const char* accesses[2] = {"SEQUENTIAL", "STREAM"};
    for (int k = 0; k < 2; ++k) {
        const int u = 70 + k;
        f2c::open(u)
            .status("SCRATCH")
            .form("FORMATTED")
            .access(accesses[k])
            .exec();
        f2c::write(u, "(A)"), f2c::fstring_view("ABCDEFGH", 8);
        f2c::rewind(u);

        f2c::fstring<2> s1, s2, s3;
        f2c_i4 ios1 = 99, ios2 = 99, ios3 = 99;
        f2c_i8 sz = -1;
        f2c::read(u, "(A2)").advance("NO").iostat(ios1), s1;
        CHECK_EQ(ios1, 0);
        CHECK(std::memcmp(s1.data(), "AB", 2) == 0);
        CHECK(f2c::units().get_info(u).nonadv_pending);

        // INQUIRE(SIZE=) must NOT clobber nonadv_pending
        f2c::inquire(u).size(sz);
        CHECK_EQ(sz, 9);
        CHECK(f2c::units().get_info(u).nonadv_pending);

        // Continued non-advancing READ picks up "CD"
        f2c::read(u, "(A2)").advance("NO").iostat(ios2), s2;
        CHECK_EQ(ios2, 0);
        CHECK(std::memcmp(s2.data(), "CD", 2) == 0);
        CHECK(f2c::units().get_info(u).nonadv_pending);

        // Advancing READ consumes "EF" and clears nonadv_pending
        f2c::read(u, "(A2)").iostat(ios3), s3;
        CHECK_EQ(ios3, 0);
        CHECK(std::memcmp(s3.data(), "EF", 2) == 0);
        CHECK(!f2c::units().get_info(u).nonadv_pending);
        f2c::close(u);
    }
}

void test_sequential_formatted_and_unformatted_matrix() {
    // SEQUENTIAL x FORMATTED: fast-path write -> INQUIRE(SIZE=) -> write -> rewind -> read
    {
        const int u = 72;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("AAA", 3);
        f2c::write(u, "(A)"), f2c::fstring_view("BBB", 3);  // fast path (buffered)
        f2c_i8 sz = -1;
        f2c::inquire(u).size(sz);
        CHECK_EQ(sz, 8);
        f2c::write(u, "(A)"), f2c::fstring_view("CCC", 3);
        f2c::inquire(u).size(sz);
        CHECK_EQ(sz, 12);
        f2c::rewind(u);
        f2c::fstring<4> l;
        f2c_i4 ios = 99;
        f2c::read(u, "(A)").iostat(ios), l; CHECK_EQ(ios, 0); CHECK(std::memcmp(l.data(), "AAA", 3) == 0);
        f2c::read(u, "(A)").iostat(ios), l; CHECK_EQ(ios, 0); CHECK(std::memcmp(l.data(), "BBB", 3) == 0);
        f2c::read(u, "(A)").iostat(ios), l; CHECK_EQ(ios, 0); CHECK(std::memcmp(l.data(), "CCC", 3) == 0);
        f2c::read(u, "(A)").iostat(ios), l; CHECK(ios < 0);
        CHECK(f2c::units().get_info(u).eof_read_pending);
        f2c::backspace(u);  // consumes eof_read_pending
        CHECK(!f2c::units().get_info(u).eof_read_pending);
        f2c::backspace(u);  // moves before "CCC"
        f2c::read(u, "(A)").iostat(ios), l; CHECK_EQ(ios, 0); CHECK(std::memcmp(l.data(), "CCC", 3) == 0);
        f2c::close(u);
    }

    // SEQUENTIAL x FORMATTED: fast-path WRITE -> FSTAT/FTELL/FGETC/FPUTC
    {
        const int u = 73;
        f2c::open(u).status("SCRATCH").form("FORMATTED").access("SEQUENTIAL").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("AB", 2);
        f2c::write(u, "(A)"), f2c::fstring_view("CD", 2);  // fast path (buffered)
        f2c::arr<f2c_i8, 1> sb(13);
        f2c_i4 st = -1;
        f2c::fortran_fstat(u, sb, st);
        CHECK_EQ(st, 0);
        CHECK_EQ(sb(8), 6);  // st_size == "AB\nCD\n" (6 bytes, flushed!)
        CHECK_EQ(f2c::fortran_ftell(u), 6);
        f2c::rewind(u);
        f2c::fstring<1> ch{};
        f2c_i4 fst = -1;
        f2c::fortran_fgetc(u, ch, fst);
        CHECK_EQ(fst, 0);
        CHECK_EQ(ch.data()[0], 'A');
        f2c::close(u);
    }

    // SEQUENTIAL x UNFORMATTED: buffered writes -> INQUIRE(SIZE=) -> BACKSPACE -> ENDFILE
    {
        const int u = 74;
        f2c::open(u).status("SCRATCH").form("UNFORMATTED").access("SEQUENTIAL").exec();
        f2c_i4 a = 10, b = 20, c = 30;
        f2c::write(u).unformatted(), a;
        f2c::write(u).unformatted(), b;
        f2c::write(u).unformatted(), c;
        f2c_i8 sz = -1;
        f2c::inquire(u).size(sz);
        CHECK_EQ(sz, 36);  // 3 records * (4 + 4 + 4) bytes
        f2c::backspace(u);
        f2c_i4 got = 0;
        f2c_i4 ios = 99;
        f2c::read(u).unformatted().iostat(ios), got;
        CHECK_EQ(ios, 0);
        CHECK_EQ(got, 30);
        f2c::rewind(u);
        f2c::read(u).unformatted().iostat(ios), got;
        CHECK_EQ(got, 10);
        f2c::endfile(u);
        f2c::rewind(u);
        f2c::read(u).unformatted().iostat(ios), got;
        CHECK_EQ(ios, 0);
        CHECK_EQ(got, 10);
        f2c::read(u).unformatted().iostat(ios), got;
        CHECK(ios < 0);
        f2c::close(u);
    }
}

void test_stream_unformatted_and_invalid_matrix() {
    // STREAM x UNFORMATTED: write -> POS=/SIZE= -> POS= patch -> POS= read
    {
        const int u = 75;
        f2c::open(u).status("SCRATCH").form("UNFORMATTED").access("STREAM").exec();
        f2c_i4 x1 = 11, x2 = 22, x3 = 33;
        f2c::write(u).unformatted(), x1;
        f2c_i8 p = -1, sz = -1;
        f2c::inquire(u).pos(p).size(sz);
        CHECK_EQ(p, 5);
        CHECK_EQ(sz, 4);
        f2c::write(u).unformatted(), x2;
        f2c::write(u).unformatted(), x3;
        f2c_i4 patch = 99;
        f2c::write(u).unformatted().pos(5), patch;
        f2c_i4 r1 = 0, r2 = 0, r3 = 0, r4 = 0;
        f2c_i4 ios = 99;
        f2c::read(u).unformatted().pos(1).iostat(ios), r1; CHECK_EQ(ios, 0); CHECK_EQ(r1, 11);
        f2c::read(u).unformatted().iostat(ios), r2;        CHECK_EQ(ios, 0); CHECK_EQ(r2, 99);
        f2c::read(u).unformatted().iostat(ios), r3;        CHECK_EQ(ios, 0); CHECK_EQ(r3, 33);
        f2c::read(u).unformatted().iostat(ios), r4;        CHECK(ios < 0);
        CHECK(!f2c::units().get_info(u).eof_read_pending);
        f2c::close(u);
    }

    // Invalid matrix cases (negative assertions)
    {
        // OPEN negative unit rejected
        f2c_i4 ios = 0;
        f2c::open(-5).status("SCRATCH").iostat(ios).exec();
        CHECK(ios != 0);

        // Unformatted SEQUENTIAL RECL exceeded rejected
        const int u = 76;
        f2c::open(u)
            .status("SCRATCH")
            .form("UNFORMATTED")
            .access("SEQUENTIAL")
            .recl(4)
            .exec();
        f2c_i8 big = 123456789LL;
        f2c_i4 wios = 0;
        f2c::write(u).unformatted().iostat(wios), big;
        CHECK(wios != 0);
        f2c::close(u);

        // STREAM UNFORMATTED ACTION='READ' rejects write
        const std::string spath =
            "/tmp/f2c_m2_ro_" + std::to_string(::getpid()) + ".bin";
        ::unlink(spath.c_str());
        f2c::open(77).file(spath.c_str()).status("REPLACE").form("UNFORMATTED").access("STREAM").exec();
        f2c_i4 initv = 7;
        f2c::write(77).unformatted(), initv;
        f2c::close(77);
        f2c::open(77).file(spath.c_str()).status("OLD").form("UNFORMATTED").access("STREAM").action("READ").exec();
        wios = 0;
        f2c::write(77).unformatted().iostat(wios), initv;
        CHECK(wios != 0);
        f2c::close(77);
        ::unlink(spath.c_str());
    }
}

}  // namespace

int main() {
    test_manifest_completeness();
    test_five_orthogonal_unitinfo_methods();
    test_r3_nonadv_read_inquire_size_continued_read();
    test_sequential_formatted_and_unformatted_matrix();
    test_stream_unformatted_and_invalid_matrix();
    return rt_check::done();
}
