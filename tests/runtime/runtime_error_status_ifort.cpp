// ifort 分支：`f2c::runtime_error` 必须以**原生运行期**的退出码结束。
//
// 与 runtime_error_status_gfortran.cpp 成对 —— 见那个文件对契约与拆分原因的
// 完整说明。要点：退出码是被对比的原生运行期的属性（gfortran 2 / ifort 24），
// 而分支由**编译期**的 `F2C_COMPILER_GFORTRAN` 选择，runtime 类的编译 flag
// 由 CMake 统一管理，所以两臂只能各占一个文件。
//
// 这个文件**不定义** `F2C_COMPILER_GFORTRAN` —— 那就是 ifort 臂。
#include "runtime/common.h"
#include "runtime/stop.h"

#include <sys/wait.h>
#include <unistd.h>

#include "check.h"

int main() {
    ::fflush(nullptr);
    const pid_t pid = ::fork();
    CHECK(pid >= 0);
    if (pid == 0) {
        f2c::runtime_error("End of file");
        ::_exit(0);   // unreachable -- runtime_error is [[noreturn]]
    }
    int status = 0;
    CHECK(::waitpid(pid, &status, 0) >= 0);
    CHECK(WIFEXITED(status));
    // 修复前这里也是 2 —— 那是**另一个**运行期的码，正是要抓的缺陷。
    CHECK_EQ(WEXITSTATUS(status), 24);
    return rt_check::done();
}
