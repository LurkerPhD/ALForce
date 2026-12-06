// gfortran 分支：`f2c::runtime_error` 必须以**原生运行期**的退出码结束。
//
// `f2c::runtime_error` 是 READ/WRITE 在没有 END=/ERR=/IOSTAT= 且无法满足时
// 给出的诊断 —— 与 `f2c::stop`（STOP 语句，退出 0）和 `fortran_error_stop`
// （SIGABRT）都不同。它的退出码**不是** Fortran 的属性，而是被对比的那个原生
// 运行期的属性，两个编译器不同：
//
//     gfortran:  Fortran runtime error: End of file     exit 2
//     ifort:                                            exit 24
//
// 两者均已实测，i4/i8 下稳定。修复前 runtime 在**两个**分支都退 2，于是生成的
// 程序与它要对拍的 ifort 参考不一致 —— 在 e2e 的 `unhandled_eof_terminates.f`
// 上暴露（LAPACK 的 cget36/cget38 形状依赖这次终止：修复前 runtime 返回
// iostat = -1，循环写出了 2.5 GB）。
//
// **任何 Fortran 夹具都钉不住它**：夹具由两个编译器各建一次，而 harness 比较
// 声明状态时只看「零 / 非零」，因为字面量是编译器特有的 —— 所以那个精确数字
// 对每个 e2e 用例都是不可见的。分支也无法从任何语料调用点走到。唯一能守住这个
// 契约的办法，就是把这一个头文件分支按两种方式各编译一次、观察状态 —— 正是
// 本文件与 runtime_error_status_ifort.cpp 在做的事。
//
// 拆成两个探针的原因：判据是**编译期**的 `F2C_COMPILER_GFORTRAN`，而 runtime
// 类的编译 flag 由 CMake 统一管理、不能逐测试加 `-D`。原 pytest 用
// `-D`/不带 `-D` 编两遍，这里由两个文件各自的 `#define` 承担。
#ifndef F2C_COMPILER_GFORTRAN
#define F2C_COMPILER_GFORTRAN
#endif
#include "runtime/common.h"
#include "runtime/stop.h"

#include <sys/wait.h>
#include <unistd.h>

#include "check.h"

int main() {
    // 判据是**子进程**的退出码，而探针自己的退出码要留给 ctest —— 故 fork。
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
    // gfortran 对同一次失败 I/O 报的就是这个码。
    CHECK_EQ(WEXITSTATUS(status), 2);
    return rt_check::done();
}
