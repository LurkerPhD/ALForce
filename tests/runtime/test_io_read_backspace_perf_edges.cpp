// Regression + deterministic syscall-budget test for formatted BACKSPACE
// (single-chunk rewind_target + last_record_start cache), read_builder DT
// format caching, and unformatted sequential READ/WRITE buffering & offset
// tracking (NJOY2016 Test21 I/O hotspots).
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>
#include <unistd.h>

#include "runtime/common.h"
#include "runtime/array_v2.h"
#include "runtime/fortran_string.h"
#include "runtime/write.h"
#include "runtime/io.h"
#include "check.h"

namespace {

using namespace f2c;

std::string make_tmp_path(const char* tag) {
    char buf[160];
    std::snprintf(buf, sizeof(buf), "/tmp/f2c_io_opt_%s_%d.dat",
                  tag, static_cast<int>(::getpid()));
    return std::string(buf);
}

long long read_self_syscr() {
#if defined(__linux__)
    std::ifstream f("/proc/self/io");
    std::string key;
    long long val = -1;
    while (f >> key >> val) {
        if (key == "syscr:") return val;
    }
#endif
    return -1;
}

void test_formatted_backspace_edges() {
    std::string path = make_tmp_path("fmt_bs");
    {
        FILE* fp = std::fopen(path.c_str(), "wb");
        CHECK(fp != nullptr);
        // 150 lines x 80 chars + '\n' (~12 KB, spans multiple 4 KB chunks),
        // mixing LF and CRLF endings.
        for (int i = 1; i <= 150; ++i) {
            char line[96];
            std::snprintf(line, sizeof(line), "LINE_%04d_%068d", i, i);
            if (i % 5 == 0) {
                std::fprintf(fp, "%s\r\n", line);
            } else {
                std::fprintf(fp, "%s\n", line);
            }
        }
        std::fclose(fp);
    }

    const int u = 71;
    f2c::open(u).file(path.c_str()).status("OLD").form("FORMATTED").access("SEQUENTIAL");

    f2c::fstring<80> s;
    f2c_i4 ios = 0;

    // 1. Sequential READ + single BACKSPACE + re-READ across > 4KB boundary
    for (int i = 1; i <= 120; ++i) {
        f2c::read(u, "(A80)").iostat(ios), s;
        CHECK_EQ(ios, 0);
        char want[32];
        std::snprintf(want, sizeof(want), "LINE_%04d_", i);
        CHECK_EQ(s.substr(1, 10), std::string(want));

        if (i == 1 || i == 5 || i == 60 || i == 100 || i == 120) {
            f2c::backspace(u);
            f2c::read(u, "(A80)").iostat(ios), s;
            CHECK_EQ(ios, 0);
            CHECK_EQ(s.substr(1, 10), std::string(want));
        }
    }

    // 2. Multiple consecutive BACKSPACEs (3 back from line 120 -> line 118)
    f2c::backspace(u);
    f2c::backspace(u);
    f2c::backspace(u);
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s.substr(1, 10), std::string("LINE_0118_"));

    // 3. Multi-record format "(A80/A80)" + single BACKSPACE -> must land on 2nd record (120)
    f2c::fstring<80> s1, s2;
    f2c::read(u, "(A80/A80)").iostat(ios), s1, s2;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s1.substr(1, 10), std::string("LINE_0119_"));
    CHECK_EQ(s2.substr(1, 10), std::string("LINE_0120_"));
    f2c::backspace(u);
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s.substr(1, 10), std::string("LINE_0120_"));

    // 4. Advance to EOF -> 1st BACKSPACE stays before EOF, 2nd rewinds to line 150
    for (int i = 121; i <= 150; ++i) {
        f2c::read(u, "(A80)").iostat(ios), s;
        CHECK_EQ(ios, 0);
    }
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK(ios < 0);  // EOF
    f2c::backspace(u);  // consumes eof_read_pending
    f2c::backspace(u);  // rewinds to start of LINE_0150_
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s.substr(1, 10), std::string("LINE_0150_"));

    // 5. REWIND + BACKSPACE at BOF (must stay at BOF without error)
    f2c::rewind(u);
    f2c::backspace(u);
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s.substr(1, 10), std::string("LINE_0001_"));

    // 6. Non-advancing READ + BACKSPACE -> must re-read full record from start
    f2c::fstring<4> p4;
    f2c::read(u, "(A4)").advance("NO").iostat(ios), p4;
    CHECK_EQ(ios, 0);
    CHECK_EQ(std::string(p4.data(), 4), std::string("LINE"));
    f2c::backspace(u);
    f2c::read(u, "(A80)").iostat(ios), s;
    CHECK_EQ(ios, 0);
    CHECK_EQ(s.substr(1, 10), std::string("LINE_0002_"));

    // 7. Mixed READ -> BACKSPACE -> WRITE overwrite -> REWIND -> READ
    f2c::close(u);
    std::string rw_path = make_tmp_path("fmt_rw");
    f2c::open(u).file(rw_path.c_str()).status("REPLACE").form("FORMATTED").access("SEQUENTIAL");
    f2c::write(u, "(I5)"), f2c_i4(10);
    f2c::write(u, "(I5)"), f2c_i4(20);
    f2c::write(u, "(I5)"), f2c_i4(30);
    f2c::rewind(u);
    f2c_i4 v = 0;
    f2c::read(u, "(I5)"), v; CHECK_EQ(v, 10);
    f2c::read(u, "(I5)"), v; CHECK_EQ(v, 20);
    f2c::backspace(u);
    f2c::write(u, "(I5)"), f2c_i4(99);
    f2c::rewind(u);
    f2c::read(u, "(I5)"), v; CHECK_EQ(v, 10);
    f2c::read(u, "(I5)"), v; CHECK_EQ(v, 99);
    f2c::read(u, "(I5)").iostat(ios), v;
    CHECK(ios < 0);  // sequential write truncated record 3
    f2c::close(u).status("DELETE");
    std::remove(path.c_str());
}

void test_dt_format_detection() {
    f2c::fstring<32> buf("   42  3.500D+00 DT   ");
    f2c_i4 iv = 0;
    f2c_r8 dv = 0.0;
    f2c_i4 ios = 0;

    // Normal numeric + D-exponent + quoted 'DT' must NOT trigger DTIO rejection
    f2c::sscanf(buf, "(I5,D11.3)").iostat(ios), iv, dv;
    CHECK_EQ(ios, 0);
    CHECK_EQ(iv, 42);

    f2c::fstring<16> qbuf("   7   8");
    f2c_i4 a = 0, b = 0;
    f2c::sscanf(qbuf, "(I4,I4)").iostat(ios), a, b;
    CHECK_EQ(ios, 0);
    CHECK_EQ(a, 7);
    CHECK_EQ(b, 8);

    // Genuine DT / dt descriptor on intrinsic item MUST reject with 5006
    f2c_i4 dt_v = 0;
    f2c::sscanf(qbuf, "(dt)").iostat(ios), dt_v;
    CHECK_EQ(ios, 5006);
    f2c::sscanf(qbuf, "(DT'tag')").iostat(ios), dt_v;
    CHECK_EQ(ios, 5006);
}

void test_unformatted_seq_read_write_and_backspace() {
    std::string path = make_tmp_path("unf_seq");
    const int u = 72;
    f2c::open(u).file(path.c_str()).status("REPLACE").form("UNFORMATTED").access("SEQUENTIAL");

    // Mix of small records and 80 KB records (NJOY2016 Test21 scratch pattern)
    const int big_n = 10000;  // 80 KB of f2c_r8
    f2c::arr<f2c_r8, 1> wbig(std::array<int, 1>{big_n});
    for (int i = 1; i <= big_n; ++i) wbig(i) = static_cast<f2c_r8>(i) * 0.25;

    f2c::write(u).unformatted(), f2c_i4(101), f2c_i4(202), f2c_i4(303);
    f2c::write(u).unformatted(), wbig;
    f2c::write(u).unformatted(), f2c_i4(404), f2c_r8(12.5);
    f2c::rewind(u);

    // 1. Partial read (under-consume record 1: read 2 of 3 ints, skip remaining 4 bytes)
    f2c_i4 a = 0, b = 0, c = 0;
    f2c_i4 ios = -1;
    f2c::read(u).unformatted().iostat(ios), a, b;
    CHECK_EQ(ios, 0);
    CHECK_EQ(a, 101);
    CHECK_EQ(b, 202);

    // 2. Full read of 80 KB record 2
    f2c::arr<f2c_r8, 1> rbig(std::array<int, 1>{big_n});
    f2c::read(u).unformatted().iostat(ios), rbig;
    CHECK_EQ(ios, 0);
    CHECK_EQ(rbig(1), 0.25);
    CHECK_EQ(rbig(big_n), static_cast<f2c_r8>(big_n) * 0.25);

    // 3. Read record 3
    f2c_i4 d = 0;
    f2c_r8 e = 0.0;
    f2c::read(u).unformatted().iostat(ios), d, e;
    CHECK_EQ(ios, 0);
    CHECK_EQ(d, 404);
    CHECK_EQ(e, 12.5);

    // 4. BACKSPACE twice -> re-read record 2, then BACKSPACE twice -> record 1 full
    f2c::backspace(u);
    f2c::backspace(u);
    rbig(1) = -1.0;
    f2c::read(u).unformatted().iostat(ios), rbig;
    CHECK_EQ(ios, 0);
    CHECK_EQ(rbig(1), 0.25);

    f2c::backspace(u);
    f2c::backspace(u);
    f2c::read(u).unformatted().iostat(ios), a, b, c;
    CHECK_EQ(ios, 0);
    CHECK_EQ(a, 101);
    CHECK_EQ(b, 202);
    CHECK_EQ(c, 303);

    // 5. Short record error (ask for 4 ints from 3-int record -> 5016)
    f2c::backspace(u);
    f2c_i4 x1 = 0, x2 = 0, x3 = 0, x4 = 0;
    f2c::read(u).unformatted().iostat(ios), x1, x2, x3, x4;
    CHECK_EQ(ios, 5016);

    f2c::close(u).status("DELETE");
}

void test_formatted_backspace_syscall_budget() {
    // 200 lines x 80 bytes (~16 KB): read + BACKSPACE + re-read every line.
    // With 64 KB stdio buffer + last_record_start cache, glibc serves the
    // entire 16 KB file + all 200 in-buffer BACKSPACEs in <= 10 read syscalls
    // (previously ~600+ read syscalls from 2x 4KB backward scan + refill).
    std::string path = make_tmp_path("bs_syscr");
    {
        FILE* fp = std::fopen(path.c_str(), "wb");
        CHECK(fp != nullptr);
        for (int i = 1; i <= 200; ++i) {
            std::fprintf(fp, "CARD_%04d_%069d\n", i, i);
        }
        std::fclose(fp);
    }

    const int u = 73;
    f2c::open(u).file(path.c_str()).status("OLD").form("FORMATTED").access("SEQUENTIAL");
    f2c::fstring<80> line;
    f2c_i4 ios = 0;

    // Warm up line 1 so rd_fgets_mode settles to fgets
    f2c::read(u, "(A80)").iostat(ios), line;
    CHECK_EQ(ios, 0);

    long long before = read_self_syscr();
    for (int i = 2; i <= 200; ++i) {
        f2c::read(u, "(A80)").iostat(ios), line;
        CHECK_EQ(ios, 0);
        f2c::backspace(u);
        f2c::read(u, "(A80)").iostat(ios), line;
        CHECK_EQ(ios, 0);
    }
    long long after = read_self_syscr();
    f2c::close(u).status("DELETE");

    if (before >= 0 && after >= 0) {
        long long delta = after - before;
        CHECK(delta <= 20);
    }
}

} // namespace

int main() {
    test_formatted_backspace_edges();
    test_dt_format_detection();
    test_unformatted_seq_read_write_and_backspace();
    test_formatted_backspace_syscall_budget();
    return rt_check::done();
}
