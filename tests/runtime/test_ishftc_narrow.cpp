// Verify f2c::ishftc on narrow unsigned-promoted integers (int8_t / int16_t).
// When SIZE < BIT_SIZE(I), ~UT(0) undergoes integer promotion to int(-1)
// unless cast back to UT before right-shifting (bits - n).
#include "runtime/common.h"

#include "check.h"

int main() {
    // R7 repro: i = 9 (0b00001001), rotate bottom 3 bits left by 1 -> 0b00001010 = 10.
    // Unfixed header computed ~uint8_t(0) >> 5 == -1 (0xff mask) -> (9 << 1) | 2 = 18.
    const f2c_i1 a = 9;
    CHECK_EQ((int)f2c::ishftc(a, 1, 3), 10);
    CHECK_EQ((int)f2c::ishftc(static_cast<f2c_i1>(-127), 1, 3), -126);
    CHECK_EQ((int)f2c::ishftc(a, -1, 3), 12);
    CHECK_EQ((int)f2c::ishftc(static_cast<f2c_i1>(0b00101100), 1, 4), 0b00101001);

    // Partial 2-byte rotation: preserve upper 12 bits, rotate low 4 bits.
    const f2c_i2 b = static_cast<f2c_i2>(0x1239);
    CHECK_EQ((int)f2c::ishftc(b, 1, 4), 0x1233);
    CHECK_EQ((int)f2c::ishftc(static_cast<f2c_i2>(-32759), 1, 3), -32758);

    // Full-width boundary controls: SIZE == BIT_SIZE(I) and negative values.
    CHECK_EQ((int)f2c::ishftc(static_cast<f2c_i1>(0x81), 1, 8),
             (int)static_cast<f2c_i1>(0x03));
    CHECK_EQ((int)f2c::ishftc(static_cast<f2c_i2>(0x8001), 1, 16),
             (int)static_cast<f2c_i2>(0x0003));

    return rt_check::done();
}
