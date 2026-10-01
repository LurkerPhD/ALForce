// An internal WRITE of a `trim(...)` result must write the STRING, not a
// pointer.
//
// NASTRAN-95 builds its SOF file names with an internal WRITE into a COMMON
// CHARACTER array:
//
//     write (sdsn(ids), '(A,".sof",I1)') trim(basename), ids
//
// `f2c::trim` returns `std::string`, and `sprintf_builder::operator,` had
// A-format arms for `const char*`, `char` and `fstring<N>` — but none for
// `std::string`, so the value reached the final `snprintf(spec, val)` where
// `%s` wants a `const char*`.  The field printed a garbage pointer:
//
//     write (sdsn(1), '(A,".sof",I1)') trim("d02022a"), 1
//       ->  "<?junk?>.sof1"        (expected "d02022a.sof1")
//
// Every internals-WRITE-built filename was corrupted that way, so NASTRAN
// opened `<?junk?>.sof1` for its SOF units.  Unit 90's file therefore did not
// exist and the direct READ failed out of bounds:
//
//     , ERROR ENCOUNTERED IN DSREAD, UNIT= 90 RECORD= 1 STATUS= 5002
//      DSNAME=<blank>
//
// which replaced the golden's SOF status report and failed the whole D02
// restart chain (13 tests).
#include "runtime/common.h"
#include "runtime/write.h"

#include <string>

#include "check.h"

int main() {
    // The exact shape NASTRAN-95 uses to name its SOF files.
    f2c::fstring<80> s;
    f2c::fstring<80> base = "d02022a";
    f2c::sprintf(s, "(A,\".sof\",I1)"), f2c::trim(base), 1;
    CHECK_EQ(std::string(s.data(), 12), std::string("d02022a.sof1"));
    return rt_check::done();
}
