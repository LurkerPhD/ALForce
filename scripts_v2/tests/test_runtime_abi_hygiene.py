"""Unit tests for scripts_v2/util/check_runtime_abi_hygiene.py (W1 / R1)."""

from __future__ import annotations

import time
from pathlib import Path

from util import check_runtime_abi_hygiene as hygiene

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_RUNTIME_DIR = REPO_ROOT / "src" / "alforce" / "runtime"


def _write(root: Path, rel: str, content: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_real_runtime_passes_default_gate_and_is_fast():
    """Real src/alforce/runtime/**/*.h passes strict default hygiene check quickly."""
    assert hygiene.ENFORCE_IO_STATE_METHODS is True
    assert hygiene.PENDING_ISSUE_31_WHITELIST == ()
    t0 = time.monotonic()
    errors = hygiene.check_runtime_dir(REAL_RUNTIME_DIR)
    elapsed = time.monotonic() - t0
    assert errors == [], f"Unexpected hygiene violations: {errors}"
    assert elapsed < 1.0, f"Hygiene scan too slow: {elapsed:.3f}s"


def test_real_runtime_passes_enforced_io_state_methods():
    """Post-W3 real runtime has zero external writes to UnitInfo state fields."""
    errors = hygiene.check_runtime_dir(
        REAL_RUNTIME_DIR,
        enforce_io_state_methods=True,
    )
    assert errors == [], f"Unexpected external UnitInfo state writes: {errors}"


def test_blocks_unwhitelisted_private_abi_tokens_including_subdirectories(tmp_path):
    """Positive cases: _priv_pad, st_parameter_dt, private structs, magic flags
    must be blocked both at top-level and inside nested subdirectories."""
    _write(
        tmp_path,
        "detail/rogue_bridge.h",
        """
        struct F2cGfcStParameterHack {
            char _priv_pad[64];
        };
        void bad(int u) {
            st_parameter_dt dt;
            for_inquire(nullptr, u, 0x12083a4ff03ULL, nullptr, nullptr);
        }
        """,
    )
    errors = hygiene.check_runtime_dir(tmp_path)
    joined = "\n".join(errors)
    assert "detail/rogue_bridge.h:" in joined
    assert "private-abi-struct" in joined
    assert "private-abi-pad" in joined
    assert "private-abi-dt" in joined
    assert "ifort-abi-magic-flags" in joined


def test_blocks_deep_nested_subdirectory_violation(tmp_path):
    """Recursive scanning covers arbitrarily nested subdirectories under runtime/."""
    _write(
        tmp_path,
        "detail/sub/deep.h",
        "struct X { char _priv_pad2[16]; };\n",
    )
    errors = hygiene.check_runtime_dir(tmp_path)
    assert len(errors) == 1
    assert "detail/sub/deep.h:1:" in errors[0]
    assert "private-abi-pad" in errors[0]


def test_blocks_exceeding_whitelist_occurrence_cap(tmp_path):
    """Adding a second magic flag call in detail/fortran_io_bridge.h exceeds the cap,
    and any occurrence outside detail/fortran_io_bridge.h (e.g. unit_manager.h) is blocked."""
    _write(
        tmp_path,
        "detail/fortran_io_bridge.h",
        """
        void ok_bridge(int u) {
            for_open(nullptr, u, 0x12083a4ff03ULL, nullptr, nullptr);
        }
        void new_unapproved_bridge(int u) {
            for_open(nullptr, u, 0x12083a4ff03ULL, nullptr, nullptr);
        }
        """,
    )
    errors = hygiene.check_runtime_dir(
        tmp_path,
        whitelist=hygiene.LEGACY_ABI_BRIDGE_WHITELIST,
    )
    assert len(errors) == 1
    assert "detail/fortran_io_bridge.h:6:" in errors[0]
    assert "ifort-abi-magic-flags" in errors[0]

    # Outside detail/fortran_io_bridge.h even a single occurrence must be rejected.
    _write(
        tmp_path,
        "unit_manager.h",
        "void stray(int u) { for_open(nullptr, u, 0x12083a4ff03ULL, nullptr, nullptr); }\n",
    )
    errors2 = hygiene.check_runtime_dir(
        tmp_path,
        whitelist=hygiene.LEGACY_ABI_BRIDGE_WHITELIST,
    )
    assert any("unit_manager.h:1:" in e and "ifort-abi-magic-flags" in e for e in errors2)


def test_clean_zero_pending_issue_31_whitelist_blocks_old_dt_and_passes_clean_code(tmp_path):
    """Emptying PENDING_ISSUE_31_WHITELIST blocks #31 patterns while allowing
    clean runtime headers and legacy bridges in detail/fortran_io_bridge.h."""
    # Pre-fix #31 code fails when pending whitelist is removed.
    _write(
        tmp_path,
        "unit_manager.h",
        """
        struct F2cGfcStParameterDt {
            char _priv_pad[32];
        };
        """,
    )
    errors = hygiene.check_runtime_dir(
        tmp_path,
        whitelist=hygiene.LEGACY_ABI_BRIDGE_WHITELIST,
    )
    assert any("private-abi-dt" in e for e in errors)
    assert any("private-abi-pad" in e for e in errors)
    assert any("private-abi-struct" in e for e in errors)

    # Post-#31 clean code with legacy bridge relocated to detail/fortran_io_bridge.h passes.
    (tmp_path / "unit_manager.h").write_text("struct UnitInfo {};\n", encoding="utf-8")
    _write(
        tmp_path,
        "detail/fortran_io_bridge.h",
        """
        struct F2cGfcStParameterCommon { int unit; };
        struct F2cGfcStParameterOpen { F2cGfcStParameterCommon common; };
        void bridge(int u) {
            for_open(nullptr, u, 0x12083a4ff03ULL, nullptr, nullptr);
            for_close(nullptr, u, 0x1208384ff00ULL, nullptr, nullptr);
        }
        """,
    )
    assert hygiene.check_runtime_dir(
        tmp_path,
        whitelist=hygiene.LEGACY_ABI_BRIDGE_WHITELIST,
    ) == []


def test_comments_and_string_literals_do_not_false_positive(tmp_path):
    """Negative case: banned tokens inside comments or string literals must pass."""
    _write(
        tmp_path,
        "detail/docs_only.h",
        r"""
        // Never use _priv_pad, st_parameter_dt, F2cGfcStParameterDt, or 0x12083a4ff03.
        /*
         * struct F2cGfcStParameterHack { char _priv_pad[1]; };
         * info.fmt_append_pos = -1;
         */
        static const char* kMsg = "st_parameter_dt _priv_pad 0x12083a4ff03";
        static const char* kRaw = R"f2c(
            info.record_open = true;
            0x12083a4ff03
        )f2c";
        """,
    )
    assert hygiene.check_runtime_dir(tmp_path, enforce_io_state_methods=True) == []


def test_io_state_method_rule_allows_unitinfo_and_reads_blocks_external_writes(tmp_path):
    """Rule 2 allows writes inside UnitInfo and read-only checks anywhere,
    while blocking direct writes outside UnitInfo when enforced."""
    _write(
        tmp_path,
        "unit_manager.h",
        """
        struct UnitInfo;
        struct UnitInfo {
            long fmt_append_pos = -1;
            long seq_trunc_end = -1;
            bool record_open = false;
            bool nonadv_pending = false;

            void invalidate_position_cache() {
                fmt_append_pos = -1;
                this->seq_trunc_end = -1;
            }
            void reset_all() {
                record_open = false;
                nonadv_pending = false;
            }
        };

        inline void UnitInfo::reset_on_reposition() {
            this->fmt_append_pos = -1;
            this->nonadv_pending = false;
        }

        inline bool reader_helper(const UnitInfo& info, const UnitInfo* p) {
            return info.fmt_append_pos >= 0
                && info.seq_trunc_end != -1
                && p->record_open == false
                && !p->nonadv_pending;
        }
        """,
    )
    assert hygiene.check_runtime_dir(tmp_path, enforce_io_state_methods=True) == []

    # Add external direct writes in write.h and detail/fast_path.h.
    _write(
        tmp_path,
        "write.h",
        """
        void fast_write(UnitInfo* u, UnitInfo& ref) {
            u->fmt_append_pos = 10;
            ref.seq_trunc_end += 4;
            u->record_open = true;
            ++ref.fmt_append_pos;
        }
        """,
    )
    _write(
        tmp_path,
        "detail/fast_read.h",
        """
        void fast_read(UnitInfo& u) {
            u.nonadv_pending = true;
            u.unformatted_rec_end = -1;
        }
        """,
    )
    # Disabled -> silent
    assert hygiene.check_runtime_dir(tmp_path, enforce_io_state_methods=False) == []
    # Enabled -> blocks all 6 direct external writes
    errors = hygiene.check_runtime_dir(tmp_path, enforce_io_state_methods=True)
    assert len(errors) == 6, errors
    assert any("write.h:3:" in e and "fmt_append_pos" in e for e in errors)
    assert any("write.h:4:" in e and "seq_trunc_end" in e for e in errors)
    assert any("write.h:5:" in e and "record_open" in e for e in errors)
    assert any("write.h:6:" in e and "fmt_append_pos" in e for e in errors)
    assert any("detail/fast_read.h:3:" in e and "nonadv_pending" in e for e in errors)
    assert any("detail/fast_read.h:4:" in e and "unformatted_rec_end" in e for e in errors)


def test_cli_main_exit_codes(tmp_path):
    """CLI exits 0 on clean directory and 1 on violation."""
    _write(tmp_path, "common.h", "inline int ok() { return 0; }\n")
    assert hygiene.main(["--runtime-dir", str(tmp_path)]) == 0

    _write(tmp_path, "detail/bad.h", "struct S { char _priv_pad[8]; };\n")
    assert hygiene.main(["--runtime-dir", str(tmp_path)]) == 1
