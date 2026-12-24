// Runtime probe for Track 5: UnitManager lifecycle consolidation (open,
// close, duplicate CLOSE with STATUS='DELETE', SCRATCH deletion, IOSTAT on
// unconnected negative/positive units, BACKSPACE/REWIND/ENDFILE/interleaved
// read-write, STREAM overwrite, and open_newunit reopen).
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>

#include "runtime/common.h"

namespace {

int g_checks = 0;
int g_fails = 0;

void check(bool cond, const char* msg, int line) {
    ++g_checks;
    if (!cond) {
        std::fprintf(stderr, "FAIL line %d: %s\n", line, msg);
        ++g_fails;
    }
}

#define CHECK(cond) check((cond), #cond, __LINE__)

bool file_exists(const std::string& path) {
    return ::access(path.c_str(), F_OK) == 0;
}

std::string read_all_file(const std::string& path) {
    FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) return "";
    std::string out;
    char buf[256];
    std::size_t n = 0;
    while ((n = std::fread(buf, 1, sizeof(buf), f)) > 0) {
        out.append(buf, n);
    }
    std::fclose(f);
    return out;
}

void test_open_close_reset_and_dup_delete() {
    const std::string path = "/tmp/f2c_um_keep_" + std::to_string(::getpid()) + ".dat";
    ::unlink(path.c_str());

    auto& um = f2c::units();
    const int u = 41;
    CHECK(um.open_unit(u, path.c_str(), "SEQUENTIAL", "FORMATTED", "REPLACE"));
    CHECK(um.is_connected(u));
    CHECK(um.is_connected_live(u));
    f2c::write(u, "(A)"), f2c::fstring_view("KEPT_OK", 7);

    // First CLOSE with STATUS='KEEP'
    f2c_i4 ios = -1;
    f2c::close(u).status("KEEP").iostat(ios).exec();
    CHECK(ios == 0);
    CHECK(!um.is_connected(u));
    CHECK(!um.is_connected_live(u));
    CHECK(!um.is_adopted_unit(u));
    CHECK(!um.registered_with_fortran(u));
    CHECK(file_exists(path));
    CHECK(read_all_file(path).find("KEPT_OK") != std::string::npos);

    // Duplicate CLOSE with STATUS='DELETE' MUST NOT delete the kept file
    ios = -1;
    f2c::close(u).status("DELETE").iostat(ios).exec();
    CHECK(ios == 0);
    CHECK(file_exists(path));
    CHECK(read_all_file(path).find("KEPT_OK") != std::string::npos);

    ::unlink(path.c_str());
}

void test_scratch_and_unconnected_iostat() {
    auto& um = f2c::units();
    const int u = 42;
    CHECK(um.open_unit(u, "", "SEQUENTIAL", "FORMATTED", "SCRATCH", "READWRITE"));
    const std::string spath = um.get_info(u).filename;
    CHECK(!spath.empty());
    CHECK(file_exists(spath));
    f2c::write(u, "(I0)"), f2c_i4(123);
    CHECK(um.rewind_unit(u));
    f2c_i4 got = 0;
    f2c_i4 rios = -1;
    f2c::read(u, "(I3)").iostat(rios), got;
    CHECK(rios == 0);
    CHECK(got == 123);

    f2c_i4 ios = -1;
    f2c::close(u).iostat(ios).exec();
    CHECK(ios == 0);
    CHECK(!um.is_connected(u));
    CHECK(!file_exists(spath));

    // Second close on closed scratch unit is safe no-op with IOSTAT=0
    ios = -1;
    f2c::close(u).iostat(ios).exec();
    CHECK(ios == 0);

    // CLOSE on unconnected negative unit sets nonzero IOSTAT
    ios = 0;
    f2c::close(-1).iostat(ios).exec();
    CHECK(ios != 0);

    // CLOSE on unconnected positive unit sets IOSTAT=0
    ios = -1;
    f2c::close(77).iostat(ios).exec();
    CHECK(ios == 0);
}

void test_backspace_rewind_endfile_and_interleaved_rw() {
    const std::string path = "/tmp/f2c_um_pos_" + std::to_string(::getpid()) + ".dat";
    ::unlink(path.c_str());

    auto& um = f2c::units();
    const int u = 43;
    CHECK(um.open_unit(u, path.c_str(), "SEQUENTIAL", "FORMATTED", "REPLACE"));
    f2c::write(u, "(A)"), f2c::fstring_view("L1", 2);
    f2c::write(u, "(A)"), f2c::fstring_view("L2", 2);
    f2c::write(u, "(A)"), f2c::fstring_view("L3", 2);

    // Rewind and read L1, L2, BACKSPACE -> re-read L2
    CHECK(um.rewind_unit(u));
    CHECK(um.backspace_unit(u));  // at BOF: safe no-op
    f2c::fstring<8> line;
    f2c_i4 ios = 0;
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L1", 2) == 0);
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L2", 2) == 0);
    CHECK(um.backspace_unit(u));
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L2", 2) == 0);
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L3", 2) == 0);

    // Read past EOF -> first BACKSPACE consumes eof_read_pending without moving
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios < 0);
    CHECK(um.get_info(u).eof_read_pending);
    CHECK(um.backspace_unit(u));
    CHECK(!um.get_info(u).eof_read_pending);
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios < 0);

    // ENDFILE truncates after L1
    CHECK(um.rewind_unit(u));
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L1", 2) == 0);
    um.endfile_unit(u);
    CHECK(um.rewind_unit(u));
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios == 0 && std::memcmp(line.data(), "L1", 2) == 0);
    f2c::read(u, "(A)").iostat(ios), line;
    CHECK(ios < 0);

    um.close_unit(u, "DELETE");
    CHECK(!file_exists(path));
}

void test_stream_overwrite_and_newunit_reopen() {
    const std::string spath = "/tmp/f2c_um_stream_" + std::to_string(::getpid()) + ".bin";
    const std::string p1 = "/tmp/f2c_um_nu1_" + std::to_string(::getpid()) + ".dat";
    const std::string p2 = "/tmp/f2c_um_nu2_" + std::to_string(::getpid()) + ".dat";
    ::unlink(spath.c_str());
    ::unlink(p1.c_str());
    ::unlink(p2.c_str());

    auto& um = f2c::units();
    const int us = 44;
    CHECK(um.open_unit(us, spath.c_str(), "STREAM", "UNFORMATTED", "REPLACE"));
    FILE* fp = um.get_fp(us);
    CHECK(fp != nullptr);
    const char init_data[4] = {'A', 'B', 'C', 'D'};
    CHECK(std::fwrite(init_data, 1, 4, fp) == 4);
    std::fflush(fp);
    CHECK(std::fseek(fp, 1, SEEK_SET) == 0);
    const char patch[2] = {'X', 'Y'};
    CHECK(std::fwrite(patch, 1, 2, fp) == 2);
    std::fflush(fp);
    um.close_unit(us, "KEEP");

    CHECK(um.open_unit(us, spath.c_str(), "STREAM", "UNFORMATTED", "OLD"));
    fp = um.get_fp(us);
    CHECK(fp != nullptr);
    char got[4] = {};
    CHECK(std::fread(got, 1, 4, fp) == 4);
    CHECK(std::memcmp(got, "AXYD", 4) == 0);
    um.close_unit(us, "DELETE");
    CHECK(!file_exists(spath));

    // open_newunit + reopen same unit with a different path closes prior connection
    int nu = -1;
    CHECK(um.open_newunit(nu, p1.c_str(), "SEQUENTIAL", "FORMATTED", "REPLACE"));
    CHECK(nu >= 10);
    f2c::write(nu, "(A)"), f2c::fstring_view("FILE1", 5);
    CHECK(um.open_unit(nu, p2.c_str(), "SEQUENTIAL", "FORMATTED", "REPLACE"));
    CHECK(um.get_info(nu).filename == p2);
    f2c::write(nu, "(A)"), f2c::fstring_view("FILE2", 5);
    um.close_unit(nu, "KEEP");
    CHECK(read_all_file(p1).find("FILE1") != std::string::npos);
    CHECK(read_all_file(p2).find("FILE2") != std::string::npos);
    ::unlink(p1.c_str());
    ::unlink(p2.c_str());
}

}  // namespace

int main() {
    test_open_close_reset_and_dup_delete();
    test_scratch_and_unconnected_iostat();
    test_backspace_rewind_endfile_and_interleaved_rw();
    test_stream_overwrite_and_newunit_reopen();
    std::printf("test_unit_manager_lifecycle: %d checks, %d failures\n",
                g_checks, g_fails);
    return g_fails == 0 ? 0 : 1;
}
