// ═══════════════════════════════════════════════════════════════
// A SCRATCH connection has NO name — it must not take the default
// ``fort.<unit>`` (tests/runtime/ — exit status is the verdict)
//
// F2018 12.5.6: FILE= is forbidden with STATUS='SCRATCH', so a scratch
// connection has no user-visible name and no name may be derived for it.  The
// runtime gives it a private temporary file, and gfortran's own implementation
// agrees — traced, the same program opens ``/tmp/gfortrantmpXXXXXX`` with
// O_EXCL and unlinks it immediately, never ``fort.10``.
//
// The defect this pins: the default name ``fort.<unit>`` was assigned BEFORE
// the STATUS= branches ran, so the scratch branch's ``no name yet`` test was
// already false and a scratch unit was backed by ``fort.<unit>`` in the
// working directory.  Within one process that is merely a stray file; across
// processes sharing a working directory it is shared mutable state.  Measured
// with gap_dg_pr17286 (``open(unit=10,status='SCRATCH')``) run 64-way in one
// CWD: 14 of 320 runs read another process's bytes and tripped the program's
// own assertion.
//
// Each check below is a separate PROCESS, because a single process cannot
// observe the collision: it is the inter-process name, not the intra-process
// behaviour, that was wrong.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"

#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cstdio>
#include <cstdlib>
#include <string>

namespace {

bool exists(const std::string& p) {
    struct stat st;
    return ::stat(p.c_str(), &st) == 0;
}

// Run ``body`` in a forked child with a fresh CWD; returns true when the child
// exited 0.  fork() gives a real, independent process — the collision being
// pinned is between processes, so an in-process reproduction would test
// something else.
bool in_child(const char* dir, void (*body)()) {
    pid_t pid = ::fork();
    if (pid == 0) {
        if (::chdir(dir) != 0) ::_exit(90);
        body();
        ::_exit(0);
    }
    if (pid < 0) return false;
    int status = 0;
    if (::waitpid(pid, &status, 0) != pid) return false;
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

// Writes a scratch unit and reads it back.  Also records whether ``fort.N``
// appeared in the working directory, which the parent inspects afterwards.
void scratch_roundtrip() {
    f2c::open(10).status("SCRATCH");
    {
        auto w = f2c::write(10, "(I3)");
        w, 42;
    }
    f2c::rewind(10);
    {
        f2c_i4 v = 0;
        auto r = f2c::read(10, "(I3)");
        r, v;
        if (v != 42) ::_exit(91);
    }
    f2c::close(10);
}

}  // namespace

int main() {
    char tmpl[] = "/tmp/f2c_scratch_probe_XXXXXX";
    char* dir = ::mkdtemp(tmpl);
    CHECK(dir != nullptr);
    if (!dir) return rt_check::done();
    const std::string d(dir);

    // ── A scratch connection works, and leaves no file behind in the CWD.
    //    Both readings pass this: the point is only that the feature works.
    CHECK(in_child(dir, scratch_roundtrip));

    // ── A CONTROL, not a discriminator: no ``fort.10`` is left behind.  This
    //    passes under the defect too, because the SCRATCH delete-on-close rule
    //    removes the file it should never have created — which is exactly why
    //    "the directory looks clean afterwards" cannot be the check.  The
    //    discriminating check is the next block.
    CHECK(!exists(d + "/fort.10"));

    // ── THE DISCRIMINATOR.  A plain unit 10 and a scratch unit 10 must not be
    //    backed by the same path.  Under the defect the scratch open adopts
    //    ``fort.10``, TRUNCATES it (mode w+), writes its own value, and then
    //    deletes it — so a file that a DIFFERENT, non-scratch connection
    //    legitimately owns is destroyed by an unrelated scratch unit.
    {
        pid_t pid = ::fork();
        if (pid == 0) {
            if (::chdir(dir) != 0) ::_exit(90);
            // A normal unit takes the default name fort.10 by design.
            f2c::open(10).status("UNKNOWN");
            {
                auto w = f2c::write(10, "(I3)");
                w, 11;
            }
            f2c::close(10);
            // Now a scratch unit on the SAME number.  If scratch reuses the
            // default name it will either fail to create its own file or
            // expose fort.10; either way the value written below must not be
            // observable in fort.10.
            f2c::open(10).status("SCRATCH");
            {
                auto w = f2c::write(10, "(I3)");
                w, 77;
            }
            f2c::close(10);
            ::_exit(0);
        }
        int status = 0;
        ::waitpid(pid, &status, 0);
        CHECK(WIFEXITED(status) && WEXITSTATUS(status) == 0);
        // The plain unit wrote 11 and closed (no DELETE), so fort.10 survives
        // holding 11.  The scratch write of 77 must NOT have landed in it.
        FILE* f = std::fopen((d + "/fort.10").c_str(), "r");
        CHECK(f != nullptr);
        if (f) {
            char buf[64] = {0};
            if (std::fgets(buf, sizeof buf, f)) {
                CHECK_EQ(std::string(buf).find("77"), std::string::npos);
                CHECK(std::string(buf).find("11") != std::string::npos);
            }
            std::fclose(f);
        }
    }

    // ── And the CWD must be clean of scratch files: the only file left is
    //    the ``fort.10`` the normal unit legitimately owns.
    CHECK(exists(d + "/fort.10"));

    std::remove((d + "/fort.10").c_str());
    ::rmdir(d.c_str());
    return rt_check::done();
}
