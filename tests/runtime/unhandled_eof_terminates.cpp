// 无 `END=`/`ERR=`/`IOSTAT=` 的 READ 撞 EOF 必须**终止**，不是留下陈旧值。
//
// 语料事实（edd 门禁 TEST 5，`cec`/`zec` 写出 **2.5–2.7 GB** 并拖垮 ctest）：
//
// `benchmarks/lapack/TESTING/EIG/cget36.f:135`（`cget38` 同）:
//
//        10 CONTINUE
//           READ( NIN, FMT = * )N, IFST, ILST       <- 没有 END=
//
// 若不终止，`n` 保持陈旧值，靠 `IF (N.EQ.0)` 退出的驱动会无限重读输入。
// gfortran 对同一形状给 `Fortran runtime error: End of file` 且非零退出。
//
// ## 为什么这个探针要 fork
//
// 红线的判据是**子进程的退出码**，而 runtime 类的 ctest 判据是**探针自己的
// 退出码** —— 两者不能是同一个进程。所以每个分支在 fork 出来的子进程里跑，
// 父进程收 `waitpid` 的状态与子进程的 stdout（重定向到临时文件）。
//
// 迁自 tests/unit/test_unhandled_eof_terminates.py（3 个程序共用一个骨架，
// 只差一行；此处合并为一次运行）。
#include "runtime/common.h"

#include <cstdio>
#include <cstring>
#include <string>

#include <sys/wait.h>
#include <unistd.h>

#include "check.h"

namespace {

enum Arm { UNHANDLED, END_ARM, IOSTAT_ARM };

// 三个分支共用的骨架：第一条记录成功，第二条在 EOF 处 —— 之后的处理就是
// 被测的那一行。
void arm_body(Arm arm) {
    f2c_i4 n = -1, a = -1, b = -1;
    { auto r = f2c::read(5); r, n, a, b; }        // 第一条记录：成功
    std::printf("read1 n=%d\n", (int)n);

    if (arm == UNHANDLED) {
        { auto r = f2c::read(5); r, n, a, b; }    // 没有 handler：撞 EOF
    } else if (arm == END_ARM) {
        auto r = f2c::read(5).end(77);
        r, n, a, b;
        if (r.was_eof()) {
            std::printf("END_BRANCH\n");
            std::fflush(stdout);
            return;
        }
    } else {
        f2c_i4 ios = 999;
        auto r = f2c::read(5);
        r.iostat_ptr.bind(ios);
        r, n, a, b;
        std::printf("iostat=%d\n", (int)ios);
    }

    std::printf("after_read n=%d\n", (int)n);
    std::fflush(stdout);
}

std::string slurp(const char* path) {
    std::string s;
    FILE* f = std::fopen(path, "r");
    if (!f) return s;
    char buf[256];
    size_t k;
    while ((k = std::fread(buf, 1, sizeof buf, f)) > 0) s.append(buf, k);
    std::fclose(f);
    return s;
}

// 在子进程里跑一个分支；*out 收到子进程的 stdout，返回值是它的退出状态
// （正常退出给退出码，被信号杀掉给负的信号号，fork/exec 失败给 -1）。
int run_arm(Arm arm, std::string& out) {
    char in_path[] = "/tmp/f2c_eof_in_XXXXXX";
    char out_path[] = "/tmp/f2c_eof_out_XXXXXX";
    int inf = ::mkstemp(in_path);
    int outf = ::mkstemp(out_path);
    if (inf < 0 || outf < 0) return -1;
    const char* record = "  1   2   3\n";
    if (::write(inf, record, std::strlen(record)) < 0) {
        ::close(inf);
        ::close(outf);
        return -1;
    }
    ::close(inf);
    ::close(outf);

    ::fflush(nullptr);
    pid_t pid = ::fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        // 子进程：换掉 stdin/stdout，跑这一分支。
        if (!std::freopen(in_path, "r", stdin)) ::_exit(97);
        if (!std::freopen(out_path, "w", stdout)) ::_exit(97);
        arm_body(arm);
        std::fflush(nullptr);
        ::_exit(0);
    }
    int status = 0;
    if (::waitpid(pid, &status, 0) < 0) return -1;
    out = slurp(out_path);
    std::remove(in_path);
    std::remove(out_path);
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return -WTERMSIG(status);
    return -1;
}

}  // namespace

int main() {
    std::string out;

    // 1. 红线：没有 END=/ERR=/IOSTAT= 时，EOF 必须终止进程。
    //    gfortran 对同一形状给 `Fortran runtime error: End of file` 且非零退出。
    const int rc_unhandled = run_arm(UNHANDLED, out);
    CHECK(rc_unhandled != 0);
    // READ 之后不再继续执行 —— 应当在 EOF 处终止。
    CHECK(out.find("after_read") == std::string::npos);

    // 2. 反向红线：给了 `END=` 就必须走那条路继续跑，不许终止。
    out.clear();
    const int rc_end = run_arm(END_ARM, out);
    CHECK_EQ(rc_end, 0);
    CHECK(out.find("END_BRANCH") != std::string::npos);

    // 3. 反向红线：请求了 `IOSTAT=` 就由调用方判断，运行期不许终止。
    out.clear();
    const int rc_ios = run_arm(IOSTAT_ARM, out);
    CHECK_EQ(rc_ios, 0);
    const size_t at = out.find("iostat=");
    CHECK(at != std::string::npos);
    if (at != std::string::npos) {
        // gfortran: EOF -> iostat < 0
        const int val = std::atoi(out.c_str() + at + std::strlen("iostat="));
        CHECK(val < 0);
    }

    return rt_check::done();
}
