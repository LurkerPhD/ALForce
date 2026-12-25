// Runtime probe for lock-free UnitManager fast-slot lookup, UnfBuf append,
// thread-local format/literal caches, read-only rejection, and unit >= 1024 fallback.
#include <atomic>
#include <cmath>
#include <cstdio>
#include <string>
#include <thread>
#include <unistd.h>
#include <vector>

#include "runtime/common.h"
#include "check.h"

namespace {

void test_concurrent_unformatted_newunit() {
    constexpr int kThreads = 8;
    constexpr int kIters = 40;
    constexpr int kRecs = 200;
    std::atomic<int> failures{0};
    std::vector<std::thread> threads;
    threads.reserve(kThreads);
    for (int t = 0; t < kThreads; ++t) {
        threads.emplace_back([t, &failures]() {
            for (int iter = 0; iter < kIters; ++iter) {
                f2c_i4 u = 0;
                f2c_i4 ios = -1;
                f2c::open()
                    .newunit(u)
                    .status("SCRATCH")
                    .form("UNFORMATTED")
                    .access("SEQUENTIAL")
                    .action("READWRITE")
                    .iostat(ios)
                    .exec();
                if (ios != 0 || u < 10) {
                    failures.fetch_add(1);
                    continue;
                }
                for (int r = 1; r <= kRecs; ++r) {
                    f2c_i4 a = t * 10000 + iter * 100 + r;
                    f2c_i4 b = r % 97;
                    double d = static_cast<double>(a) * 0.125;
                    f2c_i4 wios = -1;
                    f2c::write(u).unformatted().iostat(wios), a, b, d;
                    if (wios != 0) failures.fetch_add(1);
                }
                f2c::rewind(u);
                for (int r = 1; r <= kRecs; ++r) {
                    f2c_i4 a = 0, b = 0;
                    double d = 0.0;
                    f2c_i4 rios = -1;
                    f2c::read(u).unformatted().iostat(rios), a, b, d;
                    f2c_i4 exp_a = t * 10000 + iter * 100 + r;
                    f2c_i4 exp_b = r % 97;
                    double exp_d = static_cast<double>(exp_a) * 0.125;
                    if (rios != 0 || a != exp_a || b != exp_b || std::fabs(d - exp_d) > 1e-12) {
                        failures.fetch_add(1);
                        break;
                    }
                }
                f2c::close(u);
            }
        });
    }
    for (auto& th : threads) th.join();
    CHECK_EQ(failures.load(), 0);
}

void test_concurrent_formatted_and_literal_newunit() {
    constexpr int kThreads = 8;
    constexpr int kIters = 25;
    constexpr int kLines = 40;
    std::atomic<int> failures{0};
    std::vector<std::thread> threads;
    threads.reserve(kThreads);
    for (int t = 0; t < kThreads; ++t) {
        threads.emplace_back([t, &failures]() {
            for (int iter = 0; iter < kIters; ++iter) {
                f2c_i4 u = 0;
                f2c_i4 ios = -1;
                f2c::open()
                    .newunit(u)
                    .status("SCRATCH")
                    .form("FORMATTED")
                    .access("SEQUENTIAL")
                    .action("READWRITE")
                    .iostat(ios)
                    .exec();
                if (ios != 0 || u < 10) {
                    failures.fetch_add(1);
                    continue;
                }
                // Establish pure-append state with a formatted line first, then
                // alternate formatted + literal writes.
                for (int i = 1; i <= kLines; ++i) {
                    f2c_i4 iv = t * 1000 + i;
                    double dv = static_cast<double>(iv) * 0.5;
                    f2c::write(u, "(I6,F10.3)"), iv, dv;
                    f2c::write(u, "('LIT_LINE')", f2c::literal);
                }
                f2c::rewind(u);
                for (int i = 1; i <= kLines; ++i) {
                    f2c_i4 iv = 0;
                    double dv = 0.0;
                    f2c_i4 rios = -1;
                    f2c::read(u, "(I6,F10.3)").iostat(rios), iv, dv;
                    f2c_i4 exp_i = t * 1000 + i;
                    double exp_d = static_cast<double>(exp_i) * 0.5;
                    if (rios != 0 || iv != exp_i || std::fabs(dv - exp_d) > 1e-6) {
                        failures.fetch_add(1);
                        break;
                    }
                    f2c::fstring<8> tag;
                    f2c_i4 lios = -1;
                    f2c::read(u, "(A8)").iostat(lios), tag;
                    if (lios != 0 || std::string(tag.data(), 8) != "LIT_LINE") {
                        failures.fetch_add(1);
                        break;
                    }
                }
                f2c::close(u);
            }
        });
    }
    for (auto& th : threads) th.join();
    CHECK_EQ(failures.load(), 0);
}

void test_readonly_unit_rejected() {
    const std::string path =
        "/tmp/f2c_um_ro_" + std::to_string(::getpid()) + ".dat";
    ::unlink(path.c_str());

    const int u = 77;
    {
        f2c::open(u).file(path.c_str()).status("REPLACE").form("FORMATTED").exec();
        f2c::write(u, "(A)"), f2c::fstring_view("KEEP", 4);
        f2c::close(u);
    }

    f2c_i4 ios = -1;
    f2c::open(u).file(path.c_str()).status("OLD").form("FORMATTED").action("READ").iostat(ios).exec();
    CHECK_EQ(ios, 0);

    f2c_i4 wios = 0;
    f2c::write(u, "(A)").iostat(wios), f2c::fstring_view("BAD!", 4);
    CHECK(wios != 0);

    f2c_i4 lwios = 0;
    f2c::write(u).iostat(lwios), f2c_i4(999);
    CHECK(lwios != 0);

    f2c::close(u);

    FILE* f = std::fopen(path.c_str(), "rb");
    CHECK(f != nullptr);
    if (f) {
        char buf[64] = {0};
        std::size_t n = std::fread(buf, 1, sizeof(buf) - 1, f);
        std::fclose(f);
        std::string content(buf, n);
        CHECK(content.find("KEEP") != std::string::npos);
        CHECK(content.find("BAD!") == std::string::npos);
        CHECK(content.find("999") == std::string::npos);
    }
    ::unlink(path.c_str());
}

void test_high_unit_fallback() {
    const int u = 2000;
    f2c_i4 ios = -1;
    f2c::open(u)
        .status("SCRATCH")
        .form("UNFORMATTED")
        .access("SEQUENTIAL")
        .action("READWRITE")
        .iostat(ios)
        .exec();
    CHECK_EQ(ios, 0);

    constexpr int kRecs = 500;
    for (int i = 1; i <= kRecs; ++i) {
        f2c_i4 a = i * 3;
        f2c_i4 b = i % 31;
        double d = static_cast<double>(i) * 0.75;
        f2c::write(u).unformatted(), a, b, d;
    }
    f2c::rewind(u);
    int bad = 0;
    for (int i = 1; i <= kRecs; ++i) {
        f2c_i4 a = 0, b = 0;
        double d = 0.0;
        f2c_i4 rios = -1;
        f2c::read(u).unformatted().iostat(rios), a, b, d;
        if (rios != 0 || a != i * 3 || b != i % 31 ||
            std::fabs(d - static_cast<double>(i) * 0.75) > 1e-12) {
            ++bad;
        }
    }
    CHECK_EQ(bad, 0);
    f2c::close(u);
}

}  // namespace

int main() {
    test_concurrent_unformatted_newunit();
    test_concurrent_formatted_and_literal_newunit();
    test_readonly_unit_rejected();
    test_high_unit_fallback();
    return rt_check::done();
}
