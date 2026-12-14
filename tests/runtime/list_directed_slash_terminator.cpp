// List-directed input: a `/` directly attached to an unquoted value (e.g.
// `20 9437/` or `0 9437/ trailing comment`) terminates that value without
// corrupting it, and terminates the remaining items on the record
// (F2018 13.10.3.2, discovered on NJOY2016 Test24/Test08).
#include "runtime/common.h"
#include "runtime/io.h"

#include <cstdio>

#include "check.h"

int main() {
    std::FILE* fp = std::tmpfile();
    CHECK(fp != nullptr);
    std::fputs(" 20 9437/ trailing comment\n 100 200/\n 300/\n", fp);
    std::rewind(fp);

    f2c::list_repeat rep;
    char tok[64];
    bool is_null = false;

    // Record 1: 20, then 9437 (terminated by /), then / (terminates list)
    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(!is_null);
    CHECK(std::string(tok) == "20");

    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(!is_null);
    CHECK(std::string(tok) == "9437");

    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(is_null);
    CHECK(rep.ended);

    // Subsequent item on the same read stays null without advancing past EOF.
    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(is_null);

    // Advance past newline to Record 2, reset repeat state.
    int ch = std::getc(fp);
    CHECK(ch == '\n');
    rep = f2c::list_repeat{};

    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(!is_null && std::string(tok) == "100");
    CHECK(f2c::next_list_value(fp, rep, tok, sizeof(tok), is_null));
    CHECK(!is_null && std::string(tok) == "200");

    std::fclose(fp);
    return 0;
}
