"""Tests for A05 structured guard conditions and per-label CppIR label validation."""

from __future__ import annotations

from alforce.cpp_ir.nodes import (
    CppExternBlock,
    CppFunction,
    CppGoto,
    CppLabel,
    CppPreprocessorArm,
    CppPreprocessorChoice,
    CppTranslationUnit,
)
from alforce.cpp_ir.validation import validate_translation_unit


def _tu_with_body(body):
    fn = CppFunction(name="sub_", body=list(body))
    return CppTranslationUnit(
        source_path="demo.F90",
        extern_c_blocks=[CppExternBlock(functions=[fn])],
    )


def _unrelated_guarded_labels(start: int, count: int) -> list[CppPreprocessorChoice]:
    choices: list[CppPreprocessorChoice] = []
    for i in range(count):
        lbl = start + i
        choices.append(
            CppPreprocessorChoice(
                arms=[
                    CppPreprocessorArm(directive=f"#ifdef M_UNREL_{i}", body=[CppLabel(label=lbl)]),
                    CppPreprocessorArm(directive="#else", body=[]),
                ],
                end_directive="#endif",
            )
        )
    return choices


def test_unrelated_guarded_labels_do_not_contaminate_union_coverage_budget() -> None:
    body = [
        CppGoto(label=10),
        CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(directive="#ifdef FLAG_A", body=[CppLabel(label=10)]),
                CppPreprocessorArm(directive="#else", body=[CppLabel(label=10)]),
            ],
            end_directive="#endif",
        ),
        *_unrelated_guarded_labels(100, 11),
    ]
    diags = validate_translation_unit(_tu_with_body(body))
    assert diags == []


def test_unrelated_guarded_labels_do_not_suppress_duplicate_label_check() -> None:
    body = [
        CppLabel(label=10),
        CppLabel(label=10),
        *_unrelated_guarded_labels(100, 11),
    ]
    diags = validate_translation_unit(_tu_with_body(body))
    assert any("duplicate label label_10" in d.message for d in diags)


def test_single_label_over_atom_budget_still_catches_duplicates_and_allows_union_arms() -> None:
    arm_tree_union = CppPreprocessorChoice(
        arms=[
            CppPreprocessorArm(
                directive=" && ".join(f"defined(M_{i})" for i in range(11)),
                body=[CppLabel(label=20)],
            ),
            CppPreprocessorArm(directive="#else", body=[CppLabel(label=20)]),
        ],
        end_directive="#endif",
    )
    ok_diags = validate_translation_unit(_tu_with_body([CppGoto(label=20), arm_tree_union]))
    assert not any("no matching label" in d.message for d in ok_diags)

    dup_body = [
        CppLabel(label=20),
        CppLabel(label=20),
        CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive="#if " + " && ".join(f"defined(K_{i})" for i in range(11)),
                    body=[CppLabel(label=20)],
                ),
                CppPreprocessorArm(directive="#else", body=[]),
            ],
            end_directive="#endif",
        ),
    ]
    dup_diags = validate_translation_unit(_tu_with_body(dup_body))
    assert any("duplicate label label_20" in d.message for d in dup_diags)


def test_structured_condition_drives_validation_without_parsing_directive_text() -> None:
    cond_on = ("atom", "k_flag")
    cond_off = ("not", cond_on)
    ok_tu = _tu_with_body([
        CppGoto(label=30),
        CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive="#if OPAQUE_UNPARSEABLE_1",
                    body=[CppLabel(label=30)],
                    condition=cond_on,
                ),
                CppPreprocessorArm(
                    directive="#if OPAQUE_UNPARSEABLE_2",
                    body=[CppLabel(label=30)],
                    condition=cond_off,
                ),
            ],
            end_directive="#endif",
        ),
    ])
    assert validate_translation_unit(ok_tu) == []

    dup_tu = _tu_with_body([
        CppPreprocessorChoice(
            arms=[
                CppPreprocessorArm(
                    directive="#if OPAQUE_A",
                    body=[CppLabel(label=40)],
                    condition=cond_on,
                ),
                CppPreprocessorArm(
                    directive="#else_looks_disjoint_as_text",
                    body=[CppLabel(label=40)],
                    condition=cond_on,
                ),
            ],
            end_directive="#endif",
        ),
    ])
    dup_diags = validate_translation_unit(dup_tu)
    assert any("duplicate label label_40" in d.message for d in dup_diags)
