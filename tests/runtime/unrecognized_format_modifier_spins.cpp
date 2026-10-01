// 格式解析遇到未识别的裸 `R`/`B` 必须**前进**，不能原地自旋。
//
// 语料事实（edd 门禁 TEST 5，`ctest`/`dtest`/`stest` 及其 `_64` 共 6 个进程
// 100% CPU 空转、永不结束）：
//
// 转译器把 `WRITE(IOUNIT, FMT='( '' Matrix types:'' )')` 写成了
// `f2c::write(iounit, "( '' Matrix types:'' )", f2c::literal)` —— Fortran 的
// 双写引号 `''` 没被还原，于是格式串里出现了裸的 `R`/`B` 字母。解析器对
// 不认识的字母没有前进，指针原地不动 => 死循环。
//
// 本探针的失败形态是**挂起**：走到了最后的 CHECK 就说明每一步都返回了。
// ctest 的 TIMEOUT 是这条红线在门禁里的表现。
//
// 迁自 tests/unit/test_unrecognized_format_modifier_spins.py（3 个测试共用
// 一个探针，此处合并）。
#include "runtime/common.h"

#include <string>

#include "check.h"

namespace {

std::string conv(const char* fmt) {
    return f2c::fortran_format_to_printf(fmt);
}

}  // namespace

int main() {
    // 1. 红线：未识别的裸修饰符字母 —— 修复前这几个永久自旋。
    //    能返回即是断言（挂起会让 ctest 超时）。
    const std::string br = conv("(R)");
    const std::string brl = conv("(r)");
    const std::string bb = conv("(B)");
    const std::string bbl = conv("(b)");
    // 它们必须产出**某种** printf 格式串，而不是空转，也不该把裸字母原样
    // 当字面量输出。
    CHECK(!br.empty());
    CHECK(!brl.empty());
    CHECK(!bb.empty());
    CHECK(!bbl.empty());

    // 2. 畸形格式（D1 的产物）：这正是语料实际喂进来的形状。
    //    After D1 is fixed this string stops being produced; until then the
    //    parser must at least not hang on it.
    const std::string mangled = conv("( '' Matrix types:'' )");
    CHECK(!mangled.empty());

    // 3. 反向红线：已识别的修饰符组合必须仍然正常。
    //    `(RN,I5)` 应解析成 '%5d' —— 首字节是 '%'（0x25），且不含字面 R/N。
    const std::string rn = conv("(RN,I5)");
    const std::string bn = conv("(BN,I5)");
    CHECK(!rn.empty());
    CHECK_EQ((unsigned char)rn[0], (unsigned char)'%');
    CHECK(rn.find('R') == std::string::npos);
    CHECK(rn.find('N') == std::string::npos);
    CHECK(!bn.empty());
    CHECK_EQ((unsigned char)bn[0], (unsigned char)'%');
    CHECK(bn.find('B') == std::string::npos);

    // 4. 同一族里另一个已识别组合，确保修法没有只照顾 I5。
    const std::string ru = conv("(RU,F8.3)");
    CHECK(!ru.empty());
    CHECK_EQ((unsigned char)ru[0], (unsigned char)'%');

    return rt_check::done();
}
