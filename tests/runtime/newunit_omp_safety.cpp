#include <cerrno>
#include <thread>
#include <atomic>
#include <vector>
#include "runtime/common.h"
#include "check.h"

int main() {
    constexpr int nthreads = 8;
    constexpr int niters = 50;
    std::atomic<int> failures{0};
    std::vector<std::thread> threads;
    for (int t = 0; t < nthreads; ++t) {
        threads.emplace_back([&]() {
            for (int i = 0; i < niters; ++i) {
                f2c_i4 u = 0;
                f2c::open().newunit(u).status("SCRATCH").exec();
                if (u < 10) { failures.fetch_add(1); continue; }
                f2c::write(u), "ok", i;
                f2c::close(u);
            }
        });
    }
    for (auto& th : threads) th.join();
    CHECK_EQ(failures.load(), 0);
    return rt_check::done();
}
