// Runtime probe for Track 2: char_scalar_traits capability matrix, unified
// comparison/concatenation, assignment/substring primitives, const proxy
// enforcement, wrapper forwarding (common_ref / scalar_ptr), and separation
// between character scalar protocol and array_traits<fstrs_view>.
#include <cstring>
#include <string>
#include <type_traits>

#include "check.h"
#include "runtime/common.h"
#include "runtime/f2c_call_helpers.h"

int main() {
    using namespace f2c;

    // ── 1. Capability matrix (positive & negative admission sets) ──
    static_assert(char_scalar_traits<fstring<8>>::is_char_scalar);
    static_assert(char_scalar_traits<fstring<8>>::is_f2c_char);
    static_assert(char_scalar_traits<fstring<8>>::is_writable);
    static_assert(!char_scalar_traits<fstring<8>>::is_aliased);
    static_assert(char_scalar_traits<fstring<8>>::is_abi_scalar);
    static_assert(char_scalar_traits<fstring<8>>::length_kind == char_length_kind::compile_time);
    static_assert(char_scalar_traits<fstring<8>>::static_len == 8);

    static_assert(char_scalar_traits<fstring_view>::is_char_scalar);
    static_assert(char_scalar_traits<fstring_view>::is_f2c_char);
    static_assert(char_scalar_traits<fstring_view>::is_writable);
    static_assert(char_scalar_traits<fstring_view>::is_aliased);
    static_assert(char_scalar_traits<fstring_view>::is_abi_scalar);
    static_assert(char_scalar_traits<fstring_view>::length_kind == char_length_kind::runtime_fixed);

    static_assert(char_scalar_traits<fstring_dyn>::is_char_scalar);
    static_assert(char_scalar_traits<fstring_dyn>::is_f2c_char);
    static_assert(char_scalar_traits<fstring_dyn>::is_writable);
    static_assert(!char_scalar_traits<fstring_dyn>::is_aliased);
    static_assert(char_scalar_traits<fstring_dyn>::is_abi_scalar);
    static_assert(char_scalar_traits<fstring_dyn>::length_kind == char_length_kind::runtime_fixed);

    static_assert(char_scalar_traits<substr_proxy<fstring<8>>>::is_char_scalar);
    static_assert(char_scalar_traits<substr_proxy<fstring<8>>>::is_f2c_char);
    static_assert(char_scalar_traits<substr_proxy<fstring<8>>>::is_writable);
    static_assert(char_scalar_traits<substr_proxy<fstring<8>>>::is_aliased);
    static_assert(!char_scalar_traits<substr_proxy<fstring<8>>>::is_abi_scalar);

    static_assert(char_scalar_traits<substr_proxy<const fstring<8>>>::is_char_scalar);
    static_assert(char_scalar_traits<substr_proxy<const fstring<8>>>::is_f2c_char);
    static_assert(!char_scalar_traits<substr_proxy<const fstring<8>>>::is_writable);
    static_assert(char_scalar_traits<substr_proxy<const fstring<8>>>::is_aliased);
    static_assert(!char_scalar_traits<substr_proxy<const fstring<8>>>::is_abi_scalar);
    static_assert(!std::is_assignable_v<substr_proxy<const fstring<8>>, const char*>);
    static_assert(!std::is_copy_assignable_v<substr_proxy<const fstring<8>>>);
    static_assert(std::is_assignable_v<substr_proxy<fstring<8>>, const char*>);
    static_assert(std::is_copy_assignable_v<substr_proxy<fstring<8>>>);

    static_assert(char_scalar_traits<fortran_char>::is_char_scalar);
    static_assert(char_scalar_traits<fortran_char>::is_f2c_char);
    static_assert(char_scalar_traits<fortran_char>::is_writable);
    static_assert(!char_scalar_traits<fortran_char>::is_aliased);
    static_assert(char_scalar_traits<fortran_char>::is_abi_scalar);
    static_assert(char_scalar_traits<fortran_char>::length_kind == char_length_kind::deferred_alloc);

    static_assert(char_scalar_traits<char_component_ref>::is_char_scalar);
    static_assert(char_scalar_traits<char_component_ref>::is_f2c_char);
    static_assert(char_scalar_traits<char_component_ref>::is_writable);
    static_assert(char_scalar_traits<char_component_ref>::is_aliased);
    static_assert(!char_scalar_traits<char_component_ref>::is_abi_scalar);
    static_assert(char_scalar_traits<char_component_ref>::length_kind == char_length_kind::deferred_alloc);

    static_assert(char_scalar_traits<std::string>::is_char_scalar);
    static_assert(!char_scalar_traits<std::string>::is_f2c_char);
    static_assert(!char_scalar_traits<std::string>::is_writable);
    static_assert(!char_scalar_traits<std::string>::is_aliased);
    static_assert(!char_scalar_traits<std::string>::is_abi_scalar);

    static_assert(char_scalar_traits<const char*>::is_char_scalar);
    static_assert(!char_scalar_traits<const char*>::is_f2c_char);
    static_assert(!char_scalar_traits<const char*>::is_writable);
    static_assert(char_scalar_traits<const char*>::is_aliased);
    static_assert(!char_scalar_traits<const char*>::is_abi_scalar);

    static_assert(char_scalar_traits<char>::is_char_scalar);
    static_assert(!char_scalar_traits<char>::is_f2c_char);
    static_assert(!char_scalar_traits<char>::is_writable);
    static_assert(!char_scalar_traits<char>::is_abi_scalar);

    // Closed array vs scalar separation + alias agreement
    static_assert(!is_char_scalar_v<fstrs_view>);
    static_assert(!is_f2c_char_scalar_v<fstrs_view>);
    static_assert(!is_fstring_like_v<fstrs_view>);
    static_assert(is_f2c_array_v<fstrs_view>);
    static_assert(is_fstring_like_v<fstring<4>> == is_f2c_char_scalar_v<fstring<4>>);
    static_assert(is_fstring_like_v<char_component_ref>);
    static_assert(!is_f2c_char_binary_op_v<std::string, std::string>);
    static_assert(!is_f2c_char_binary_op_v<const char*, const char*>);
    static_assert(!is_f2c_char_binary_op_v<char, char>);
    static_assert(!is_f2c_char_binary_op_v<fstring<4>, int>);
    static_assert(detail::is_abi_char<fstring<4>>::value);
    static_assert(detail::is_abi_char<fstring_view>::value);
    static_assert(detail::is_abi_char<fstring_dyn>::value);
    static_assert(detail::is_abi_char<fortran_char>::value);
    static_assert(!detail::is_abi_char<substr_proxy<fstring<4>>>::value);
    static_assert(!detail::is_abi_char<char_component_ref>::value);
    static_assert(detail::is_abi_char<fstrs_view>::value);
    static_assert(detail::is_abi_char<common_ref<fstring<4>>>::value);

    // ── 2. Trailing blanks, zero-length, and all 6 relational operators ──
    fstring<5> fs5("abc");
    fstring<3> fs3("abc");
    fstring<5> fs5b("abd");
    fstring<0> fs0("");
    char vbuf[6] = {'a', 'b', 'c', ' ', ' ', ' '};
    fstring_view fv(vbuf, 6);
    fstring_dyn fd(std::string("abc "));
    fortran_char fc;
    fc = "abc  ";
    std::string ss("abc");
    const fstring<5> cfs5("abc");
    auto cpx = cfs5({1, 3});

    CHECK(fs5 == fs3);
    CHECK(!(fs5 != fs3));
    CHECK(fs5 < fs5b);
    CHECK(fs5 <= fs3);
    CHECK(fs5b > fs3);
    CHECK(fs5 >= fs3);
    CHECK(fs0 == "");
    CHECK(fs0 == fstring<3>("   "));
    CHECK(fs0 == std::string(""));
    CHECK(fs0 < "a");
    CHECK("a" > fs0);
    CHECK(fs5 == fv);
    CHECK(fv == fs5);
    CHECK(fs5 == fd);
    CHECK(fd == fs5);
    CHECK(fd == ss);
    CHECK(ss == fd);
    CHECK(fd < std::string("abd"));
    CHECK(std::string("abd") > fd);
    CHECK(fc == fv);
    CHECK(fv == fc);
    CHECK(fc == cpx);
    CHECK(cpx == fc);
    CHECK(cpx == "abc");
    CHECK("abc" == cpx);
    CHECK(cpx < "abd");
    CHECK(fstring<1>('Z') == 'Z');
    CHECK('Z' == fstring<3>("Z"));
    CHECK(fc <= std::string("abc  "));
    CHECK(std::string("abb") < fc);

    // Zero-length dyn / view / fortran_char / proxy
    fstring_dyn fd0(0);
    fstring_view fv0(vbuf, 0);
    fortran_char fc0;
    auto px0 = cfs5({4, 2});
    CHECK(fd0 == fs0);
    CHECK(fv0 == fd0);
    CHECK(fc0 == fv0);
    CHECK(px0 == fc0);
    CHECK_EQ((fd0 + fc0).size(), size_t(0));

    // ── 3. Concatenation + embedded NUL preservation ──
    auto fixed_cat = fs3 + fstring<2>("de");
    static_assert(std::is_same_v<decltype(fixed_cat), fstring<5>>);
    CHECK(fixed_cat == "abcde");

    fstring<3> nul_a("a\0b");
    fstring<2> nul_b("\0z");
    std::string mixed_cat = nul_a + fstring_view(nul_b.data(), 2);
    CHECK_EQ(mixed_cat.size(), size_t(5));
    CHECK_EQ(mixed_cat[1], '\0');
    CHECK_EQ(mixed_cat[2], 'b');
    CHECK_EQ(mixed_cat[3], '\0');
    CHECK_EQ(mixed_cat[4], 'z');

    std::string dyn_char = fd + '!';
    CHECK_EQ(dyn_char, std::string("abc !"));
    std::string char_fc = '>' + fc;
    CHECK_EQ(char_fc, std::string(">abc  "));
    CHECK_EQ(cpx + std::string("xy"), std::string("abcxy"));
    CHECK_EQ(std::string("12") + cpx, std::string("12abc"));

    // ── 4. Truncation, padding, overlapping self-views/substrings, realloc ──
    fstring<6> ov("abcdef");
    ov = fstring_view(ov.data() + 2, 4);
    CHECK(ov == "cdef  ");
    ov = "abcdef";
    ov = ov({3, 6});
    CHECK(ov == "cdef  ");
    ov = "abcdef";
    ov({1, 4}) = ov({3, 6});
    CHECK(ov == "cdefef");

    // Truncation / padding
    fstring<4> sh;
    sh = std::string("123456");
    CHECK(sh == "1234");
    sh = 'x';
    CHECK(sh == "x   ");
    fstring<0> zero_dst;
    zero_dst = 'z';
    CHECK_EQ(zero_dst.len(), size_t(0));

    // fstring_view / fstring_dyn / fortran_char cross assignments
    char vwbuf[5] = {'1', '2', '3', '4', '5'};
    fstring_view vw(vwbuf, 5);
    fortran_char fc_src;
    fc_src = "pq\0r";
    // Use fstring<4> with embedded NUL to avoid C-string truncation.
    fc_src = fstring<4>("pq\0r");
    vw = fc_src;
    CHECK_EQ(vw.data()[0], 'p');
    CHECK_EQ(vw.data()[1], 'q');
    CHECK_EQ(vw.data()[2], '\0');
    CHECK_EQ(vw.data()[3], 'r');
    CHECK_EQ(vw.data()[4], ' ');

    fstring_dyn fd_dst(4);
    fd_dst = fc_src;
    CHECK_EQ(fd_dst.len(), size_t(4));
    CHECK_EQ(fd_dst.data()[2], '\0');
    fd_dst = cfs5({2, 4});
    CHECK(fd_dst == "bc  ");

    // Deferred-length allocatable self-substring + char assignment realloc
    fortran_char df;
    df = "abcdef";
    df = df({3, 5});
    CHECK_EQ(df.len(), size_t(3));
    CHECK(df == "cde");
    df = 'q';
    CHECK_EQ(df.len(), size_t(1));
    CHECK(df == "q");
    df.deallocate();
    df = 'w';
    CHECK_EQ(df.len(), size_t(1));
    CHECK(df == "w");

    // Const substring read on fstring_dyn and fortran_char
    const fstring_dyn cfd(std::string("hello"));
    CHECK(cfd({2, 4}) == "ell");
    const fortran_char cfc = df;
    CHECK(cfc({1, 1}) == "w");

    // Proxy assignment from fstring_dyn / fortran_char (preserves embedded NUL)
    fstring<6> pdst("xxxxxx");
    pdst({2, 5}) = fc_src;
    CHECK_EQ(pdst.data()[0], 'x');
    CHECK_EQ(pdst.data()[1], 'p');
    CHECK_EQ(pdst.data()[2], 'q');
    CHECK_EQ(pdst.data()[3], '\0');
    CHECK_EQ(pdst.data()[4], 'r');
    CHECK_EQ(pdst.data()[5], 'x');

    // ── 5. char_component_ref: commit-on-write, no move-steal ──
    char_component_storage st{};
#ifdef F2C_ABI_IFORT
    size_t st_len = 0;
#else
    size_t st_len = 0;
#endif
    {
        char_component_ref r(st, st_len);
        r = "hello";
        r({1, 2}) = "HE";
        r.write_substr(4, 5, fstring_dyn(std::string("LO")));
        CHECK(r == "HElLO");
    }
    {
        const char_component_ref cr(st, st_len);
        fortran_char copied = char_component_ref(st, st_len);
        CHECK(cr == "HElLO");
        CHECK(copied == "HElLO");
#ifdef F2C_ABI_IFORT
        CHECK(st.base_addr != nullptr);
        CHECK(st.base_addr != copied.data());
#else
        CHECK(st.data != nullptr);
        CHECK(st.data != copied.data());
#endif
        copied.deallocate();
    }
    {
        char_component_ref r(st, st_len);
        r.deallocate();
    }

    // ── 6. common_ref & scalar_ptr two-sided comparisons / concat ──
    char cbuf[16]{};
    int coff = 0;
    common_ref<fstring<4>> cr1, cr2;
    cr1._bind(cbuf, coff);
    cr2._bind(cbuf, coff);
    cr1 = fstring<4>("ab");
    cr2 = fstring<4>("ac");
    CHECK(cr1 < cr2);
    CHECK(cr1 <= cr2);
    CHECK(cr2 > cr1);
    CHECK(cr2 >= cr1);
    CHECK(cr1 != cr2);
    CHECK(cr1 == fstring<2>("ab"));
    CHECK(cr1 < "ac");
    CHECK("aa" < cr1);
    CHECK((cr1 + cr2) == "ab  ac  ");

    scalar_ptr<fstring<4>> sp1, sp2;
    sp1.resize();
    sp2.resize();
    *sp1.ptr_ = "ab";
    *sp2.ptr_ = "ac";
    CHECK(sp1 < sp2);
    CHECK(sp1 != sp2);
    CHECK(sp1 == cr1);
    CHECK(cr1 == sp1);
    CHECK(sp1 < "ac");
    CHECK("aa" < sp1);
    sp1.deallocate();
    sp2.deallocate();

    // ── 7. Borrowed fstrs_view reversed slice vs owned snapshot ──
    char abuf[9] = {'a', '1', ' ', 'b', '2', ' ', 'c', '3', ' '};
    fstrs_view av(abuf, 3, {3});
    CHECK_EQ(array_traits<fstrs_view>::size(av), size_t(3));
    CHECK_EQ(char_array_elem_len(av), size_t(3));
    auto rev = av({3, 1, -1});
    auto snap = rev.to_arr();
    CHECK(snap.flat_elem(0) == "c3");
    CHECK(snap.flat_elem(2) == "a1");
    rev.flat_elem(0) = "ZZ";
    CHECK(std::memcmp(abuf + 6, "ZZ ", 3) == 0);
    CHECK(snap.flat_elem(0) == "c3");

    // ── 8. Clean up heap storage ──
    fc_src.deallocate();
    df.deallocate();
    fc.deallocate();
    return rt_check::done();
}
