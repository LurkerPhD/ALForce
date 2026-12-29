// W2-M3 / W5-A String Protocol Orthogonal Matrix (deterministic 4-class manifest).
//
// Manifest (4 classes per R2/R5):
//   Class 1 — Supported:
//     Operands: fstring<N>, fstring_view, fstring_dyn, fortran_char,
//               char_component_ref, substr_proxy<S>, _fstr_concat<SA,SB>,
//               const char (&)[N] (no decay_t!), const char*, char,
//               std::string, scalar_ptr<S>, common_ref<T>.
//     Groups (legally grouped by Fortran signature):
//       G1: INDEX / SCAN / VERIFY (BACK=.FALSE./.TRUE., KIND=4/8)
//       G2: ==, !=, <, <=, >, >=, str_eq..str_ge, str_rel_eq..str_rel_ge,
//           lge/lgt/lle/llt (all 4 comparison families unified on char_compare)
//       G3: LEN_TRIM / ICHAR (KIND=4/8, no BACK=)
//       G4: TRIM / ADJUSTL / ADJUSTR / REPEAT / operator+ (no BACK=, no KIND=)
//     Properties: embedded NUL, explicit length, trailing blanks, literal array
//                 non-decay, lazy/temp concat, substr_proxy lifetime & aliasing,
//                 null scalar_ptr / unallocated fortran_char safety.
//   Class 2 — Gap:
//     None open (Issue #30 trailing-blank/empty-back INDEX bugs and W5-A
//     std::decay_t literal decay fixed on this branch).
//   Class 3 — Invalid (negative SFINAE / trait rejection):
//     Non-character types (int, double, fstrs_view) rejected by char_scalar_traits;
//     non-f2c binary pairs (char[N] vs char[M], std::string vs std::string,
//     char vs char) rejected by is_f2c_char_binary_op_v; const substr_proxy
//     rejected for assignment; LEN_TRIM/ICHAR with invalid arg count rejected.
//   Class 4 — N/A (excluded by Fortran 2018 standard, not generated):
//     - LEN_TRIM x BACK= (F2018 16.9.114 has no BACK argument)
//     - ICHAR x BACK= (F2018 16.9.94 has KIND=, no BACK=)
//     - ==/!=/</<=/>/>=/LGE/LGT/LLE/LLT x BACK=/KIND= (no BACK=/KIND=)
//     - TRIM/ADJUSTL/ADJUSTR/REPEAT x BACK=/KIND= (no BACK=/KIND=)

#include <cstring>
#include <string>
#include <string_view>
#include <type_traits>

#include "check.h"
#include "runtime/common.h"

using namespace f2c;

namespace {

template<typename T, typename = void>
struct can_len_trim_2 : std::false_type {};
template<typename T>
struct can_len_trim_2<T, std::void_t<decltype(f2c::len_trim(std::declval<const T&>(), true))>>
    : std::true_type {};

template<typename T, typename = void>
struct can_ichar_2 : std::false_type {};
template<typename T>
struct can_ichar_2<T, std::void_t<decltype(f2c::ichar(std::declval<const T&>(), true))>>
    : std::true_type {};

template<typename A, typename B>
void check_all_4_cmp_families(const A& a, const B& b, int expected_sign) {
    const bool eq = (expected_sign == 0);
    const bool ne = (expected_sign != 0);
    const bool lt = (expected_sign < 0);
    const bool le = (expected_sign <= 0);
    const bool gt = (expected_sign > 0);
    const bool ge = (expected_sign >= 0);

    // Family 1: char_compare (and operator==..>= when at least one is f2c char)
    const int c = char_compare(a, b);
    CHECK_EQ(c == 0, eq);
    CHECK_EQ(c < 0, lt);
    CHECK_EQ(c > 0, gt);
    if constexpr (is_f2c_char_binary_op_v<A, B>) {
        CHECK_EQ((a == b), eq);
        CHECK_EQ((a != b), ne);
        CHECK_EQ((a < b), lt);
        CHECK_EQ((a <= b), le);
        CHECK_EQ((a > b), gt);
        CHECK_EQ((a >= b), ge);
    }

    // Family 2: str_rel_*
    CHECK_EQ(str_rel_eq(a, b), eq);
    CHECK_EQ(str_rel_ne(a, b), ne);
    CHECK_EQ(str_rel_lt(a, b), lt);
    CHECK_EQ(str_rel_le(a, b), le);
    CHECK_EQ(str_rel_gt(a, b), gt);
    CHECK_EQ(str_rel_ge(a, b), ge);

    // Family 3: str_*
    CHECK_EQ(str_eq(a, b), eq);
    CHECK_EQ(str_ne(a, b), ne);
    CHECK_EQ(str_lt(a, b), lt);
    CHECK_EQ(str_le(a, b), le);
    CHECK_EQ(str_gt(a, b), gt);
    CHECK_EQ(str_ge(a, b), ge);

    // Family 4: lge/lgt/lle/llt
    CHECK_EQ(lge(a, b), ge);
    CHECK_EQ(lgt(a, b), gt);
    CHECK_EQ(lle(a, b), le);
    CHECK_EQ(llt(a, b), lt);
}

} // namespace

int main() {
    // ── 1. Compile-time proof: literal arrays do NOT decay (R5) ──
    using lit3_t = decltype("a\0b");
    static_assert(std::is_same_v<lit3_t, const char (&)[4]>);
    static_assert(std::is_same_v<remove_cvref_t<lit3_t>, char[4]>);
    static_assert(is_char_scalar_v<lit3_t>);
    static_assert(!is_f2c_char_scalar_v<lit3_t>);
    static_assert(char_scalar_traits<remove_cvref_t<lit3_t>>::length_kind
                  == char_length_kind::compile_time);
    static_assert(char_scalar_traits<remove_cvref_t<lit3_t>>::static_len == 3);
    static_assert(char_scalar_traits<const char[4]>::static_len == 3);
    static_assert(char_scalar_traits<char[1]>::static_len == 0);
    static_assert(is_f2c_char_binary_op_v<fstring<3>, lit3_t>);
    static_assert(is_f2c_char_binary_op_v<lit3_t, fstring<3>>);

    // scalar_ptr<S> and common_ref<T> registered directly in char_scalar_traits
    static_assert(is_char_scalar_v<scalar_ptr<fstring<4>>>);
    static_assert(is_f2c_char_scalar_v<scalar_ptr<fstring<4>>>);
    static_assert(char_scalar_traits<scalar_ptr<fstring<4>>>::length_kind
                  == char_length_kind::runtime_fixed);
    static_assert(!is_char_scalar_v<scalar_ptr<int>>);

    static_assert(is_char_scalar_v<common_ref<fstring<4>>>);
    static_assert(is_f2c_char_scalar_v<common_ref<fstring<4>>>);
    static_assert(is_char_abi_scalar_v<common_ref<fstring<4>>>);
    static_assert(!is_char_scalar_v<common_ref<int>>);

    // Class 3 (Invalid / negative checks)
    static_assert(!is_char_scalar_v<int>);
    static_assert(!is_char_scalar_v<double>);
    static_assert(!is_char_scalar_v<fstrs_view>);
    static_assert(!is_f2c_char_binary_op_v<const char (&)[4], const char (&)[4]>);
    static_assert(!is_f2c_char_binary_op_v<std::string, std::string>);
    static_assert(!is_f2c_char_binary_op_v<char, char>);
    static_assert(!std::is_assignable_v<substr_proxy<const fstring<4>>, const char*>);
    // Class 4 N/A sanity: len_trim / ichar do NOT take a BACK= bool parameter
    static_assert(!can_len_trim_2<fstring<4>>::value);
    static_assert(!can_ichar_2<fstring<4>>::value);

    // ── 2. Build all scalar CHARACTER representations with embedded NUL + trailing blanks ──
    fstring<5> fs_nul("a\0b  ");
    fstring<3> fs3_nul("a\0b");
    fstring<3> fs3_hi("a\0c");
    char raw_v[5] = {'a', '\0', 'b', ' ', ' '};
    fstring_view fv_nul(raw_v, 5);
    fstring_dyn fd_nul(5);
    fd_nul = fs_nul;
    fortran_char fc_nul;
    fc_nul = fs_nul;
    std::string ss_nul("a\0b", 3);
    auto px_nul = fs_nul({1, 3});
    auto lazy_nul = fstring_view(raw_v, 2) + "b  "; // "a\0" + "b  " -> "a\0b  "

    char cbuf[16]{};
    int coff = 0;
    common_ref<fstring<5>> cr_nul;
    cr_nul._bind(cbuf, coff);
    cr_nul = fs_nul;

    scalar_ptr<fstring<5>> sp_nul, sp_empty;
    sp_nul.resize();
    *sp_nul.ptr_ = fs_nul;

    char_component_storage comp_st{};
    size_t comp_len = 0;
    {
        char_component_ref cref(comp_st, comp_len);
        cref = fs_nul;

        // _slen / _sptr / _to_ascii_sv agree on exact length (including embedded NUL)
        CHECK_EQ(_slen("a\0b"), size_t(3));
        CHECK_EQ(_slen(fs_nul), size_t(5));
        CHECK_EQ(_slen(fv_nul), size_t(5));
        CHECK_EQ(_slen(fd_nul), size_t(5));
        CHECK_EQ(_slen(fc_nul), size_t(5));
        CHECK_EQ(_slen(cref), size_t(5));
        CHECK_EQ(_slen(px_nul), size_t(3));
        CHECK_EQ(_slen(lazy_nul), size_t(5));
        CHECK_EQ(_slen(cr_nul), size_t(5));
        CHECK_EQ(_slen(sp_nul), size_t(5));
        CHECK_EQ(_slen(sp_empty), size_t(0));
        CHECK_EQ(_slen('\0'), size_t(1));
        CHECK_EQ(_to_ascii_sv("a\0b").size(), size_t(3));
        CHECK_EQ(_to_ascii_sv(cr_nul).size(), size_t(5));
        CHECK_EQ(_to_ascii_sv(sp_nul).size(), size_t(5));
        CHECK_EQ(_to_ascii_sv(px_nul).size(), size_t(3));

        // ── 3. G2: All 4 comparison families agree across representations & embedded NULs ──
        check_all_4_cmp_families(fs3_nul, "a\0b", 0);
        check_all_4_cmp_families("a\0b", fs3_nul, 0);
        check_all_4_cmp_families(fs_nul, "a\0b", 0);   // trailing blanks padded equal
        check_all_4_cmp_families("a\0b", fs_nul, 0);
        check_all_4_cmp_families(fs3_nul, "a\0c", -1); // byte after NUL decides order!
        check_all_4_cmp_families("a\0c", fs3_nul, 1);
        check_all_4_cmp_families("a\0b", "a\0c", -1);  // literal vs literal via char_compare/str_eq/lge
        check_all_4_cmp_families(fv_nul, "a\0b", 0);
        check_all_4_cmp_families(fd_nul, "a\0b", 0);
        check_all_4_cmp_families(fc_nul, "a\0b", 0);
        check_all_4_cmp_families(cref, "a\0b", 0);
        check_all_4_cmp_families(px_nul, "a\0b", 0);
        check_all_4_cmp_families(lazy_nul, "a\0b", 0);
        check_all_4_cmp_families(cr_nul, "a\0b", 0);
        check_all_4_cmp_families(sp_nul, "a\0b", 0);
        check_all_4_cmp_families(ss_nul, fs_nul, 0);
        check_all_4_cmp_families(fs_nul, fs3_hi, -1);
        fortran_char fc_empty;
        check_all_4_cmp_families(fc_empty, fstring<3>("   "), 0); // unallocated == all blanks
        CHECK(str_eq(sp_empty, fstring<3>("   ")));
        CHECK(str_rel_eq(sp_empty, ""));
        CHECK(lge(sp_empty, "   ") && lle(sp_empty, "   "));
        check_all_4_cmp_families(fstring<1>('\0'), '\0', 0);
        check_all_4_cmp_families(fstring<1>('\0'), ' ', -1);      // 0x00 < 0x20

        // ── 4. G1: INDEX / SCAN / VERIFY (BACK=.F./.T., KIND=4/8, NULs, trailing blanks) ──
        // INDEX: trailing blanks in needle NOT trimmed (Issue #30)
        CHECK_EQ(f2c::index(fstring<3>("ab "), fstring<3>("b  ")), 0);
        CHECK_EQ(f2c::index(fstring<3>("ab "), fstring<3>("   ")), 0);
        CHECK_EQ(f2c::index(fstring<4>("ab  "), fstring<3>("b  ")), 2);
        // INDEX: empty needle forward = 1, back = LEN + 1
        CHECK_EQ(f2c::index(fs_nul, "", false), 1);
        CHECK_EQ(f2c::index(fs_nul, "", true), 6);
        CHECK_EQ(f2c::index(fv_nul, "", true), 6);
        CHECK_EQ(f2c::index(fd_nul, "", true), 6);
        CHECK_EQ(f2c::index(fc_nul, "", true), 6);
        CHECK_EQ(f2c::index(px_nul, "", true), 4);
        CHECK_EQ(f2c::index(fstring<0>(""), "", true), 1);
        // INDEX: embedded NUL in literal haystack & literal needle (no decay_t!)
        CHECK_EQ(f2c::index("a\0b\0c", "\0", false), 2);
        CHECK_EQ(f2c::index("a\0b\0c", "\0", true), 4);
        CHECK_EQ(f2c::index("a\0b\0c", "\0b"), 2);
        CHECK_EQ(f2c::index(fs_nul, "\0b"), 2);
        CHECK_EQ(f2c::index(cr_nul, "\0b"), 2);
        CHECK_EQ(f2c::index(sp_nul, "\0b"), 2);
        CHECK_EQ(f2c::index(cref, '\0'), 2);
        CHECK_EQ(f2c::index(lazy_nul, px_nul), 1);
        CHECK_EQ(f2c::index<f2c_i8>(fs_nul, 'b', true), f2c_i8(3));
        CHECK_EQ(f2c::index<f2c_i8>('\0', '\0'), f2c_i8(1));
        CHECK_EQ(f2c::index(sp_empty, "a"), 0);
        CHECK_EQ(f2c::index(sp_empty, "", true), 1);

        // SCAN: embedded NUL, trailing blanks in set, char set, KIND=8
        CHECK_EQ(f2c::scan("a\0b", '\0'), 2);
        CHECK_EQ(f2c::scan("a\0b", "\0b", false), 2);
        CHECK_EQ(f2c::scan("a\0b", "\0b", true), 3);
        CHECK_EQ(f2c::scan(fs_nul, ' ', false), 4);
        CHECK_EQ(f2c::scan(fs_nul, ' ', true), 5);
        CHECK_EQ(f2c::scan<f2c_i8>(cr_nul, "\0", false), f2c_i8(2));
        CHECK_EQ(f2c::scan(sp_nul, "b"), 3);
        CHECK_EQ(f2c::scan(px_nul, ""), 0);

        // VERIFY: embedded NUL, empty set, char set, trailing blanks
        CHECK_EQ(f2c::verify("a\0b", "a\0", false), 3);
        CHECK_EQ(f2c::verify("a\0b", "a\0", true), 3);
        CHECK_EQ(f2c::verify("aaa", 'a'), 0);
        CHECK_EQ(f2c::verify(fs_nul, "a\0b", false), 4); // first space
        CHECK_EQ(f2c::verify(fs_nul, "a\0b ", false), 0);
        CHECK_EQ(f2c::verify(fs_nul, "", false), 1);
        CHECK_EQ(f2c::verify(fs_nul, "", true), 5);
        CHECK_EQ(f2c::verify<f2c_i8>(cref, "a", false), f2c_i8(2));

        // ── 5. G3: LEN_TRIM & ICHAR (KIND=4/8, embedded NUL, all reps) ──
        CHECK_EQ(f2c::len_trim("a\0b  "), 3);
        CHECK_EQ(f2c::len_trim(fs_nul), 3);
        CHECK_EQ(f2c::len_trim(fv_nul), 3);
        CHECK_EQ(f2c::len_trim(fd_nul), 3);
        CHECK_EQ(f2c::len_trim(fc_nul), 3);
        CHECK_EQ(f2c::len_trim(cref), 3);
        CHECK_EQ(f2c::len_trim(px_nul), 3);
        CHECK_EQ(f2c::len_trim(lazy_nul), 3);
        CHECK_EQ(f2c::len_trim(cr_nul), 3);
        CHECK_EQ(f2c::len_trim(sp_nul), 3);
        CHECK_EQ(f2c::len_trim(sp_empty), 0);
        CHECK_EQ(f2c::len_trim(' '), 0);
        CHECK_EQ(f2c::len_trim('\0'), 1);
        CHECK_EQ(f2c::len_trim<f2c_i8>(fs_nul), f2c_i8(3));

        CHECK_EQ(f2c::ichar("Z\0"), 90);
        CHECK_EQ(f2c::ichar("\0Z"), 0);
        CHECK_EQ(f2c::ichar(fs_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(fv_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(fd_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(fc_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(cref), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(fs_nul({2, 2})), 0); // embedded NUL via substr_proxy!
        CHECK_EQ(f2c::ichar(cr_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar(sp_nul), static_cast<int>('a'));
        CHECK_EQ(f2c::ichar<f2c_i8>(fs_nul({3, 3})), f2c_i8('b'));

        // ── 6. G4: TRIM / ADJUSTL / ADJUSTR / REPEAT / operator+ (embedded NUL + lifetime) ──
        auto t_fv = f2c::trim(fv_nul);
        static_assert(std::is_same_v<decltype(t_fv), fstring_view>);
        CHECK_EQ(t_fv.len(), size_t(3));
        CHECK_EQ(t_fv.data()[1], '\0');
        CHECK_EQ(f2c::trim("a\0b  ").size(), size_t(3));
        CHECK_EQ(f2c::trim(fs_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(fd_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(fc_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(cref).size(), size_t(3));
        CHECK_EQ(f2c::trim(px_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(lazy_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(cr_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(sp_nul).size(), size_t(3));
        CHECK_EQ(f2c::trim(sp_empty).size(), size_t(0));

        fstring<5> pad_left("  a\0b");
        auto al_fs = f2c::adjustl(pad_left);
        static_assert(std::is_same_v<decltype(al_fs), fstring<5>>);
        CHECK(al_fs == fs_nul);
        CHECK(f2c::adjustl("  a\0b") == fs_nul);
        CHECK(f2c::adjustl(pad_left({1, 5})) == fs_nul);
        auto ar_fs = f2c::adjstr(fs_nul);
        static_assert(std::is_same_v<decltype(ar_fs), fstring<5>>);
        CHECK(ar_fs == pad_left);
        CHECK(f2c::adjstr("a\0b  ") == pad_left);
        CHECK(f2c::adjstr(fv_nul) == pad_left);
        CHECK(f2c::adjstr(fd_nul) == pad_left);
        CHECK(f2c::adjstr(fc_nul) == pad_left);
        CHECK(f2c::adjstr(cref) == pad_left);
        CHECK(f2c::adjstr(sp_nul) == pad_left);
        CHECK(f2c::adjstr(cr_nul) == pad_left);

        // REPEAT with embedded NUL and i8 count
        std::string rep_lit = f2c::repeat("a\0", f2c_i8(3));
        CHECK_EQ(rep_lit.size(), size_t(6));
        CHECK_EQ(rep_lit[1], '\0');
        CHECK_EQ(rep_lit[4], 'a');
        CHECK_EQ(rep_lit[5], '\0');
        CHECK_EQ(f2c::repeat(px_nul, 2).size(), size_t(6));
        CHECK_EQ(f2c::repeat(cr_nul, 0).size(), size_t(0));
        CHECK_EQ(f2c::repeat(sp_nul, 2).size(), size_t(10));

        // Concatenation (eager & lazy _fstr_concat) preserving embedded NUL in literals!
        std::string cat_fs_lit = fs3_nul + "c\0d";
        CHECK_EQ(cat_fs_lit.size(), size_t(6));
        CHECK_EQ(cat_fs_lit[1], '\0');
        CHECK_EQ(cat_fs_lit[4], '\0');
        CHECK_EQ(cat_fs_lit[5], 'd');

        auto cat_lazy = fstring_view(raw_v, 3) + "c\0d";
        CHECK_EQ(cat_lazy.len(), size_t(6));
        std::string cat_lazy_str = cat_lazy.str();
        CHECK_EQ(cat_lazy_str.size(), size_t(6));
        CHECK_EQ(cat_lazy_str[1], '\0');
        CHECK_EQ(cat_lazy_str[4], '\0');
        CHECK_EQ(cat_lazy_str[5], 'd');

        // scalar_ptr and common_ref concatenation
        CHECK_EQ((sp_nul + "z").size(), size_t(6));
        CHECK_EQ((cr_nul + "z").size(), size_t(6));
        auto cr_cat = cr_nul + fstring<2>("xy");
        static_assert(std::is_same_v<decltype(cr_cat), fstring<7>>);
        CHECK_EQ(cr_cat.len(), size_t(7));

        // substr_proxy lifetime & overlapping self-assign
        fstring<6> life("abcdef");
        life({2, 5}) = life({1, 4});
        CHECK(life == "aabcdf");
        CHECK_EQ(f2c::index(life({1, 6}), life({2, 3})), 2);
        CHECK_EQ(f2c::trim(life({1, 4}) + "  "), std::string("aabc"));

        cref.deallocate();
    }

    sp_nul.deallocate();
    fc_nul.deallocate();
    return rt_check::done();
}
