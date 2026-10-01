// 列表制导 READ 读 CHARACTER 时，带引号的值必须剥掉两侧分隔符。
//
// 语料事实（edd 门禁 TEST 5：8 个 BLAS 测试器 `xblat2{s,d,c,z}` 与
// `xblat3{s,d,c,z}` 全部失败）：
//
// `BLAS/TESTING/{s,d,c,z}blat2.in` 的第一行是
//
//     'cblat2_64.out'      NAME OF SUMMARY OUTPUT FILE
//
// 驱动用列表制导读这个文件名（`READ( NIN, FMT = * )SUMMRY`）。定界符不是值的
// 一部分（F2018 13.10.3.2）：读成 `'cblat2_64.out'`（带引号）会让 ctest 按
// 这个不存在的路径找输出文件；多吞一个 token 会把说明文字也读进去。
//
// 迁自 tests/unit/test_list_directed_char_delimiters.py（3 个测试共用一个
// 探针、一份 stdin，此处合并为一次运行）。
#include "runtime/common.h"

#include <cstdio>
#include <cstring>
#include <string>

#include <unistd.h>

#include "check.h"

namespace {

// 把一段文本写进临时文件再指到 stdin 上：ctest 给探针的是 /dev/null，
// 而这里需要一份确定的输入（unit 5 就是 stdin，unit_manager.h）。
bool feed(const char* text) {
    char path[] = "/tmp/f2c_delim_XXXXXX";
    int fd = ::mkstemp(path);
    if (fd < 0) return false;
    if (::write(fd, text, std::strlen(text)) < 0) {
        ::close(fd);
        ::remove(path);
        return false;
    }
    ::close(fd);
    if (!std::freopen(path, "r", stdin)) {
        ::remove(path);
        return false;
    }
    ::remove(path);
    return true;
}

// 固定长 CHARACTER 是空格填充的，填充不是值的一部分；定界符若没剥掉则会
// 露出来，所以这里取到第一个 NUL 或空格为止 —— 断言看的是**值本身**。
template <size_t N>
std::string read_one() {
    f2c::fstring<N> s;
    f2c::read(5), s;
    std::string out;
    for (size_t i = 0; i < s.capacity(); ++i) {
        char c = s.data()[i];
        if (c == '\0') break;
        if (c == ' ') continue;
        out.push_back(c);
    }
    return out;
}

}  // namespace

int main() {
    static const char* STDIN_TEXT =
        "'quoted.out'\n"
        "\"dquoted.out\"\n"
        "bare.out\n"
        "   indented.out\n"
        "'sblat2.out'      NAME OF SUMMARY OUTPUT FILE\n";
    CHECK(feed(STDIN_TEXT));

    // 红线：`'x'` 与 `"x"` 都必须读出 `x`（不带定界符）。
    CHECK_EQ(read_one<32>(), std::string("quoted.out"));
    CHECK_EQ(read_one<32>(), std::string("dquoted.out"));

    // 反向红线：不带定界符的 token 原样读出（含跳过前导空格）。
    CHECK_EQ(read_one<32>(), std::string("bare.out"));
    CHECK_EQ(read_one<32>(), std::string("indented.out"));

    // 真实语料那一行：读出来必须是 `sblat2.out`（去定界符、且不吃掉后面的
    // 说明文字）。带引号 => ctest 找不到输出文件；含说明文字 => 读超了一个
    // token。
    CHECK_EQ(read_one<32>(), std::string("sblat2.out"));

    return rt_check::done();
}
