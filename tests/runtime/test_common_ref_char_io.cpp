// Regression test for common_ref<fstring<N>> across internal I/O (sscanf,
// sprintf, sprintf_to/sub, namelist internal, DTIO internal_io_end),
// external I/O (open/close/inquire/inquire_file/read/write/iomsg/iostat/
// fgetc/fputc/unlink), string intrinsics/substrings, and dyn_view/alias_view
// format & character arrays.
//
// Directly covers the NASTRAN M3-A mis/ffread.cpp:749 pattern:
//   f2c::common_ref<f2c::fstring<48>> a48 = f2c::alias<f2c::fstring<48>>(a5);
//   f2c::sscanf(a48, "(12A4)"), ...;
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <unistd.h>

#include "runtime/common.h"
#include "runtime/array_v2.h"
#include "runtime/fortran_string.h"
#include "runtime/write.h"
#include "runtime/io.h"
#include "runtime/namelist.h"
#include "check.h"

namespace {

using namespace f2c;

void test_sscanf_common_ref() {
    // Exact NASTRAN mis/ffread.cpp:749 pattern: EQUIVALENCE of CHARACTER*48
    // over a 12-element CHARACTER*4 (or integer) buffer.
    f2c::fstring<4> a5[12];
    for (int i = 0; i < 12; ++i) {
        char buf[5];
        std::snprintf(buf, sizeof(buf), "W%02d ", i + 1);
        a5[i] = buf;
    }
    f2c::common_ref<f2c::fstring<48>> a48 = f2c::alias<f2c::fstring<48>>(a5);

    f2c::arr<f2c::fstring<4>, 1> out(std::array<int, 1>{12});
    f2c::sscanf(a48, "(12A4)"), out;
    CHECK_EQ(std::string(out(1).data(), 4), std::string("W01 "));
    CHECK_EQ(std::string(out(6).data(), 4), std::string("W06 "));
    CHECK_EQ(std::string(out(12).data(), 4), std::string("W12 "));

    // List-directed sscanf(common_ref<fstring<N>>)
    f2c::fstring<32> num_raw("   42   -17   ");
    auto num_ref = f2c::alias<f2c::fstring<32>>(num_raw);
    f2c_i4 x = 0, y = 0;
    f2c::sscanf(num_ref), x, y;
    CHECK_EQ(x, 42);
    CHECK_EQ(y, -17);

    // sscanf with fstring<N> and common_ref<fstring<N>> format operands
    f2c::fstring<12> fmt_raw("(I5,I6)     ");
    auto fmt_ref = f2c::alias<f2c::fstring<12>>(fmt_raw);
    f2c_i4 p = 0, q = 0;
    f2c::sscanf(num_ref, fmt_raw), p, q;
    CHECK_EQ(p, 42);
    CHECK_EQ(q, -17);

    p = 0; q = 0;
    f2c::sscanf(num_ref, fmt_ref), p, q;
    CHECK_EQ(p, 42);
    CHECK_EQ(q, -17);
}

void test_sprintf_common_ref() {
    f2c::fstring<32> raw("                                ");
    auto cref = f2c::alias<f2c::fstring<32>>(raw);
    f2c_i4 ios_raw = -1;
    auto ios = f2c::alias<f2c_i4>(ios_raw);

    // Formatted sprintf with const char* format
    f2c::sprintf(cref, "(I4,1X,A4)").iostat(ios), f2c_i4(123), "ABCD";
    CHECK_EQ(ios_raw, 0);
    CHECK_EQ(std::string(raw.data(), 9), std::string(" 123 ABCD"));

    // Formatted sprintf with common_ref<fstring<N>> format
    f2c::fstring<10> fmt_raw("(I5,A3)   ");
    auto fmt_ref = f2c::alias<f2c::fstring<10>>(fmt_raw);
    f2c::sprintf(cref, fmt_ref), f2c_i4(99), "XYZ";
    CHECK_EQ(std::string(raw.data(), 8), std::string("   99XYZ"));

    // Substring-range sprintf (const char* and scalar char format)
    cref = "0123456789ABCDEFGHIJKLMNOPQRSTUV";
    f2c::sprintf(cref, 3, 6, "(I4)"), f2c_i4(77);
    CHECK_EQ(std::string(raw.data(), 8), std::string("01  7767"));

    f2c::fstring<6> fmt2_raw("(A2)  ");
    auto fmt2_ref = f2c::alias<f2c::fstring<6>>(fmt2_raw);
    f2c::sprintf(cref, 7, 8, fmt2_ref), "ZZ";
    CHECK_EQ(std::string(raw.data(), 10), std::string("01  77ZZ89"));

    // Character-array format (dyn_view<fstring<4>, 1, true>)
    f2c::fstring<4> fmt_elems[2] = {f2c::fstring<4>("(I3,"), f2c::fstring<4>("A2) ")};
    f2c::dyn_view<f2c::fstring<4>, 1, true> fmt_dv(fmt_elems, std::array<int, 1>{2});
    f2c::sprintf(cref, fmt_dv), f2c_i4(7), "OK";
    CHECK_EQ(std::string(raw.data(), 5), std::string("  7OK"));

    cref = "--------                        ";
    f2c::sprintf(cref, 2, 6, fmt_dv), f2c_i4(8), "HI";
    CHECK_EQ(std::string(raw.data(), 8), std::string("-  8HI--"));

    // List-directed sprintf + rvalue common_ref target
    f2c::sprintf(cref), f2c_i4(55);
    f2c_i4 readback = 0;
    f2c::sscanf(cref), readback;
    CHECK_EQ(readback, 55);

    f2c::sprintf(f2c::alias<f2c::fstring<32>>(raw), "(I6)"), f2c_i4(4321);
    CHECK_EQ(std::string(raw.data(), 6), std::string("  4321"));

    // sprintf_to / sprintf_sub
    f2c::sprintf_to(cref, "(I3,A2)", f2c_i4(9), "AB");
    CHECK_EQ(std::string(raw.data(), 5), std::string("  9AB"));
    f2c::sprintf_sub(cref, 6, 8, "(I3)", f2c_i4(42));
    CHECK_EQ(std::string(raw.data(), 8), std::string("  9AB 42"));
}

void test_open_inquire_iomsg_common_ref() {
    char tmp_path[128];
    std::snprintf(tmp_path, sizeof(tmp_path), "/tmp/f2c_cref_io_%d.txt",
                  static_cast<int>(::getpid()));

    f2c::fstring<128> path_raw(tmp_path);
    auto path_ref = f2c::alias<f2c::fstring<128>>(path_raw);
    f2c::fstring<16> status_raw("REPLACE         ");
    auto status_ref = f2c::alias<f2c::fstring<16>>(status_raw);
    f2c::fstring<16> form_raw("FORMATTED       ");
    auto form_ref = f2c::alias<f2c::fstring<16>>(form_raw);
    f2c::fstring<16> access_raw("SEQUENTIAL      ");
    auto access_ref = f2c::alias<f2c::fstring<16>>(access_raw);
    f2c::fstring<64> iomsg_raw("");
    auto iomsg_ref = f2c::alias<f2c::fstring<64>>(iomsg_raw);
    f2c::fstring<128> name_raw("");
    auto name_ref = f2c::alias<f2c::fstring<128>>(name_raw);

    f2c_i4 unit_raw = 0, ios_raw = -1, num_raw = -1;
    f2c_l4 ex_raw(0), op_raw(0), nm_raw(0);
    auto unit_ref = f2c::alias<f2c_i4>(unit_raw);
    auto ios_ref  = f2c::alias<f2c_i4>(ios_raw);
    auto num_ref  = f2c::alias<f2c_i4>(num_raw);
    auto ex_ref   = f2c::alias<f2c_l4>(ex_raw);
    auto op_ref   = f2c::alias<f2c_l4>(op_raw);
    auto nm_ref   = f2c::alias<f2c_l4>(nm_raw);

    f2c::open()
        .newunit(unit_ref)
        .file(path_ref)
        .status(status_ref)
        .form(form_ref)
        .access(access_ref)
        .iostat(ios_ref);
    CHECK_EQ(ios_raw, 0);
    CHECK(unit_raw > 0);

    // Write via common_ref<fstring<N>> and Hollerith/char dyn_view formats
    f2c::fstring<8> wfmt_raw("(I4)    ");
    auto wfmt_ref = f2c::alias<f2c::fstring<8>>(wfmt_raw);
    f2c::write(unit_raw, wfmt_ref).iostat(ios_ref).iomsg(iomsg_ref), f2c_i4(321);
    CHECK_EQ(ios_raw, 0);

    f2c_i4 hfmt_buf[1] = {f2c::hollerith<f2c_i4>("(I4)")};
    f2c::dyn_view<f2c_i4, 1, true> hfmt_dv(hfmt_buf, std::array<int, 1>{1});
    f2c::write(unit_raw, hfmt_dv), f2c_i4(654);

    f2c::fstring<4> cfmt_buf[1] = {f2c::fstring<4>("(I4)")};
    f2c::dyn_view<f2c::fstring<4>, 1, true> cfmt_dv(cfmt_buf, std::array<int, 1>{1});
    f2c::write(unit_raw, cfmt_dv), f2c_i4(987);

    // Rewind + read back using common_ref / dyn_view formats
    f2c::rewind(unit_raw).iostat(ios_ref).iomsg(iomsg_ref);
    CHECK_EQ(ios_raw, 0);

    f2c_i4 v1 = 0, v2 = 0, v3 = 0;
    f2c::read(unit_raw, wfmt_ref).iostat(ios_ref).iomsg(iomsg_ref), v1;
    CHECK_EQ(ios_raw, 0);
    CHECK_EQ(v1, 321);

    f2c::read(unit_raw, hfmt_dv), v2;
    CHECK_EQ(v2, 654);

    f2c::read(unit_raw, cfmt_dv), v3;
    CHECK_EQ(v3, 987);

    // Inquire by unit and by file with common_ref targets
    f2c::inquire(unit_raw)
        .exist(ex_ref)
        .opened(op_ref)
        .named(nm_ref)
        .number(num_ref)
        .name(name_ref.data(), static_cast<int>(name_ref.capacity()))
        .iostat(ios_ref);
    CHECK_EQ(ios_raw, 0);
    CHECK(static_cast<bool>(ex_raw));
    CHECK(static_cast<bool>(op_raw));
    CHECK(static_cast<bool>(nm_raw));
    CHECK_EQ(num_raw, unit_raw);
    CHECK_EQ(f2c::trim(name_ref), std::string(tmp_path));

    ex_raw = f2c_l4(0);
    op_raw = f2c_l4(0);
    num_raw = -1;
    f2c::inquire_file(path_ref)
        .exist(ex_ref)
        .opened(op_ref)
        .number(num_ref)
        .iostat(ios_ref);
    CHECK_EQ(ios_raw, 0);
    CHECK(static_cast<bool>(ex_raw));
    CHECK(static_cast<bool>(op_raw));
    CHECK_EQ(num_raw, unit_raw);

    // fputc / fgetc with common_ref<fstring<N>>
    f2c::rewind(unit_raw);
    f2c::fstring<4> ch_raw("Q   ");
    auto ch_ref = f2c::alias<f2c::fstring<4>>(ch_raw);
    f2c_i4 st_raw = -1;
    auto st_ref = f2c::alias<f2c_i4>(st_raw);
    f2c::fortran_fgetc(unit_raw, ch_ref, st_ref);
    CHECK_EQ(st_raw, 0);
    CHECK_EQ(ch_raw.data()[0], ' ');

    // Close + unlink via common_ref<fstring<N>>
    f2c::fstring<8> keep_raw("KEEP    ");
    auto keep_ref = f2c::alias<f2c::fstring<8>>(keep_raw);
    f2c::close(unit_raw).status(keep_ref).iostat(ios_ref).iomsg(iomsg_ref);
    CHECK_EQ(ios_raw, 0);

    // Close an invalid negative unit to exercise iomsg_var::bind(common_ref)
    iomsg_ref = "";
    f2c::close(-999).iostat(ios_ref).iomsg(iomsg_ref);
    CHECK(ios_raw != 0);
    CHECK(f2c::len_trim(iomsg_ref) > 0);

    f2c::unlink(path_ref, st_ref);
    CHECK_EQ(st_raw, 0);
}

void test_string_ops_namelist_and_views() {
    // Substring, assignment, intrinsics, io_scalar_length on common_ref<fstring<N>>
    f2c::fstring<16> s_raw("  HELLO WORLD   ");
    auto s_ref = f2c::alias<f2c::fstring<16>>(s_raw);

    CHECK_EQ(f2c::len(s_ref), 16);
    CHECK_EQ(f2c::len_trim(s_ref), 13);
    CHECK_EQ(f2c::lnblnk(s_ref), 13);
    CHECK_EQ(f2c::index(s_ref, "WORLD"), 9);
    CHECK_EQ(f2c::trim(s_ref), std::string("  HELLO WORLD"));
    CHECK_EQ(s_ref.substr(3, 7), std::string("HELLO"));
    CHECK_EQ(s_ref.substr_from(9), std::string("WORLD   "));
    CHECK_EQ(s_ref(3), 'H');
    CHECK_EQ(f2c::io_scalar_length<decltype(s_ref)>::value(s_ref), 16LL);
    CHECK_EQ(f2c::char_array_elem_len(s_ref), static_cast<size_t>(16));

    s_ref.write_substr(3, 7, "ALFOR");
    CHECK_EQ(s_ref.substr(3, 7), std::string("ALFOR"));

    f2c::fstring<5> sub_raw("CE123");
    auto sub_ref = f2c::alias<f2c::fstring<5>>(sub_raw);
    s_ref.write_substr(9, 13, sub_ref);
    CHECK_EQ(s_ref.substr(9, 13), std::string("CE123"));

    f2c::assign(s_ref, f2c::fstring_view("ASSIGNED", 8));
    CHECK_EQ(f2c::trim(s_ref), std::string("ASSIGNED"));

    // getenv / get_environment_variable / getarg / get_command_argument
    ::setenv("F2C_TEST_CREF_ENV", "VAL99", 1);
    f2c::fstring<20> env_name_raw("F2C_TEST_CREF_ENV   ");
    f2c::fstring<16> env_val_raw("");
    auto env_name_ref = f2c::alias<f2c::fstring<20>>(env_name_raw);
    auto env_val_ref  = f2c::alias<f2c::fstring<16>>(env_val_raw);
    f2c::getenv(env_name_ref, env_val_ref);
    CHECK_EQ(f2c::trim(env_val_ref), std::string("VAL99"));

    env_val_ref = "";
    f2c_i4 elen = 0, estat = -1;
    f2c::get_environment_variable(env_name_ref, env_val_ref, elen, estat);
    CHECK_EQ(estat, 0);
    CHECK_EQ(elen, 5);
    CHECK_EQ(f2c::trim(env_val_ref), std::string("VAL99"));

    f2c::fstring<32> arg0_raw("");
    auto arg0_ref = f2c::alias<f2c::fstring<32>>(arg0_raw);
    f2c::getarg(0, arg0_ref);
    f2c::get_command_argument(0, arg0_ref);

    // Internal namelist read/write with common_ref<fstring<N>>
    f2c::fstring<64> nml_raw("");
    auto nml_ref = f2c::alias<f2c::fstring<64>>(nml_raw);
    f2c_i4 n_in = 77, n_out = 0;
    f2c::write_namelist_internal(nml_ref, "G").add("N", n_in);
    f2c::read_namelist_internal(nml_ref, "G").add("N", n_out);
    CHECK_EQ(n_out, 77);

    // DTIO internal_io_begin / internal_io_end with common_ref<fstring<N>>
    f2c::fstring<24> dtio_raw("");
    auto dtio_ref = f2c::alias<f2c::fstring<24>>(dtio_raw);
    f2c::internal_io_begin();
    f2c::write(f2c::internal_unit_number, "(A)"), "DTIO_OK";
    f2c::internal_io_end(dtio_ref);
    CHECK_EQ(f2c::trim(dtio_ref), std::string("DTIO_OK"));

    // alias_view and dyn_view character arrays: len / sscanf_array / sprintf_array
    f2c::fstring<8> arr_raw[2] = {f2c::fstring<8>("   11   "),
                                  f2c::fstring<8>("   22   ")};
    f2c::alias_view<f2c::fstring<8>, 1> av(arr_raw, std::array<int, 1>{2});
    f2c::dyn_view<f2c::fstring<8>, 1, true> dv(arr_raw, std::array<int, 1>{2});
    CHECK_EQ(f2c::len(av), 8);
    CHECK_EQ(f2c::len(dv), 8);

    f2c_i4 a1 = 0, a2 = 0;
    f2c::sscanf_array(dv, "(I8)"), a1, a2;
    CHECK_EQ(a1, 11);
    CHECK_EQ(a2, 22);

    f2c::sprintf_array(dv, "(I8)"), f2c_i4(33), f2c_i4(44);
    f2c::sscanf_array(av, "(I8)"), a1, a2;
    CHECK_EQ(a1, 33);
    CHECK_EQ(a2, 44);
}

} // namespace

int main() {
    test_sscanf_common_ref();
    test_sprintf_common_ref();
    test_open_inquire_iomsg_common_ref();
    test_string_ops_namelist_and_views();
    return rt_check::done();
}
