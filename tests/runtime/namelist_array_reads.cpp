// NAMELIST 的**数组**必须可读,不只是标量。
//
// NASTRAN-95 声明两个数组并按名读它们,发射器写成一句
// `add("ftn", ftn)` / `add("sof", sof)`：
//
//     character(len=80), dimension(11:21) :: ftn
//     character(len=80), dimension(10)    :: sof
//
//     nastran.cpp:339: error: no matching function for call to
//         'f2c::namelist_read_builder::add(const char [4],
//                                          f2c::arr<f2c::fstring<80> >&)'
//
// 读入器当时有 INTEGER / REAL / 单个 `fstring<N>` 的重载,没有字符串**数组**
// 的 —— 语料里每个数组 namelist 都编不过。
//
// 它必须接受的写法,就是语料自己的牌组
// (`benchmarks/NASTRAN-95/bin/nastran.nml`) 实际写出来的;这一点值得写死,
// 因为第一版修复是对着**猜的**写法(`FTN = 'a','b','c'`)写的,而树里没有
// 任何牌组这么写：
//
//     &memory
//       dbmem = 12000000          <- `=` 两侧都有空格
//       ocmem =  2000000
//     /
//     &funits
//       ftn(11) = 'NONE'          <- 每行一个元素,带**下标**
//       ftn(12) = 'NONE'
//       ...
//       ftn(21) = 'NONE'
//     /
//
// 由此三件事：名字后面跟空格再跟 `=`(还可能带下标),所以匹配字面 `FTN=`
// 什么都找不到;数组是**逐元素**填的,不是逗号串(逗号串合法且仍可用,但语料
// 走的是下标);每个组的头必须**按名**匹配,因为一个 builder 从一条流里读好几
// 个组,得跳过排在它前面的。
//
// 迁自 tests/unit/test_a_namelist_array_reads.py（6 个测试,各编一小段;此处
// 合并为一次运行,每节独立 tmpfile）。
#include "runtime/common.h"
#include "runtime/namelist.h"

#include <cstdio>
#include <string>

#include "check.h"

namespace {

std::string two(const f2c::fstring<80>& s) { return s.substr(0, 2); }

// 每个用例一条独立的流：builder 会推进文件位置，共用会让后一节读到前一节的
// 尾巴(见 list_directed_complex_and_eof 里同样的教训)。
FILE* stream(const char* text) {
    FILE* f = std::tmpfile();
    if (!f) return nullptr;
    std::fputs(text, f);
    std::rewind(f);
    return f;
}

}  // namespace

int main() {
    // 1. 逗号串写法(合法,但**不是**语料走的形状)。
    {
        FILE* f = stream("&funits\n  ftn = 'aa','bb','cc'\n/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c::arr<f2c::fstring<80>> ftn(3);
            f2c_i4 ios = -1;
            {
                f2c::namelist_read_builder b(f, "funits");
                b.add("ftn", ftn).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ(two(ftn(1)), std::string("aa"));
            CHECK_EQ(two(ftn(2)), std::string("bb"));
            CHECK_EQ(two(ftn(3)), std::string("cc"));
            std::fclose(f);
        }
    }

    // 2. 重复计数必须展开。
    {
        FILE* f = stream("&funits\n  ftn = 3*'zz'\n/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c::arr<f2c::fstring<80>> ftn(3);
            f2c_i4 ios = -1;
            {
                f2c::namelist_read_builder b(f, "funits");
                b.add("ftn", ftn).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ(two(ftn(1)), std::string("zz"));
            CHECK_EQ(two(ftn(2)), std::string("zz"));
            CHECK_EQ(two(ftn(3)), std::string("zz"));
            std::fclose(f);
        }
    }

    // 3. `dimension(11:21)` 把元素 11 存在槽 0 —— 串从数组**自己的起点**填充,
    //    这正是语料的 `ftn(11)` 读回来的东西。
    {
        FILE* f = stream("&funits\n  ftn = 'first','second'\n/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c::arr<f2c::fstring<80>> ftn(2);
            ftn.set_lbound(0, 11);
            f2c_i4 ios = -1;
            {
                f2c::namelist_read_builder b(f, "funits");
                b.add("ftn", ftn).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ(ftn(11).substr(0, 5), std::string("first"));
            CHECK_EQ(ftn(12).substr(0, 6), std::string("second"));
            std::fclose(f);
        }
    }

    // 4. 语料自己的写法：每行一个**带下标**的元素。
    //    `nastran.nml` 写 `ftn(11) = 'NONE'` 一直到 `ftn(21)`,不是一串 ——
    //    所以这才是语料依赖的形状。下标是 **Fortran 下标**：配
    //    `set_lbound(0, 11)` 时 `ftn(11)` 是槽 0。
    {
        FILE* f = stream("&funits\n"
                         "  ftn(11) = 'NONE'\n"
                         "  ftn(12) = 'scratch'\n"
                         "  ftn(21) = 'out'\n"
                         "/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c::arr<f2c::fstring<80>> ftn((21) - (11) + 1);
            ftn.set_lbound(0, 11);
            f2c_i4 ios = -1;
            {
                f2c::namelist_read_builder b(f, "funits");
                b.add("ftn", ftn).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ(ftn(11).substr(0, 4), std::string("NONE"));
            CHECK_EQ(ftn(12).substr(0, 7), std::string("scratch"));
            CHECK_EQ(ftn(21).substr(0, 3), std::string("out"));
            std::fclose(f);
        }
    }

    // 5. builder 要从**含别的组**的流里按名找到自己那个组。
    //    `nastran.f90` 从同一个打开单元按牌组顺序读 `memory`、`directories`、
    //    `funits`、`sdsnfiles`,所以组头必须按名匹配 —— 读到第一个 `&` 就停的
    //    读入器会返回**另一个**组的数据(或者什么都没有)。
    {
        FILE* f = stream("&memory\n  dbmem = 1\n/\n"
                         "&funits\n  ftn(11) = 'later'\n/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c::arr<f2c::fstring<80>> ftn(1);
            ftn.set_lbound(0, 11);
            f2c_i4 ios = -1;
            {
                f2c::namelist_read_builder b(f, "funits");
                b.add("ftn", ftn).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ(ftn(11).substr(0, 5), std::string("later"));
            std::fclose(f);
        }
    }

    // 6. 同一牌组里的标量写法 —— `dbmem = 12000000`。`=` 两侧的空格正是牌组
    //    写的,匹配字面 `DBMEM=` 的一个也读不到。`memory` 读失败比别的组更要命：
    //    `nastran.f90` 的 `case default` 会打印 "Error reading the memory
    //    namelist." 然后 STOP。
    {
        FILE* f = stream("&memory\n  dbmem = 12000000\n  ocmem =  2000000\n/\n");
        CHECK(f != nullptr);
        if (f) {
            f2c_i4 dbmem = -1, ocmem = -1, ios = -9;
            {
                f2c::namelist_read_builder b(f, "memory");
                b.add("dbmem", dbmem).add("ocmem", ocmem).iostat(ios);
            }
            CHECK_EQ((int)ios, 0);
            CHECK_EQ((int)dbmem, 12000000);
            CHECK_EQ((int)ocmem, 2000000);
            std::fclose(f);
        }
    }

    return rt_check::done();
}
