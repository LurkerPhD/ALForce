from src.ast_nodes import Program, Subroutine
from src.hir.source_event_builder import (
    build_source_event_file,
    source_token_dag_from_data,
    token_dag_from_source_file,
)
from src.parser.guarded import GuardedSyntaxChoice, parse_token_dag
from src.parser.guarded import GuardedParseError
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def test_guarded_complete_units_parse_and_common_suffix_is_shared():
    source = (
        "#if FEATURE\n"
        "program left\nend program left\n"
        "#else\n"
        "program right\nend program right\n"
        "#endif\n"
        "subroutine shared\nend subroutine shared\n"
    )
    source_file = build_source_event_file(source, "/src/guarded-units.F90")
    dag = token_dag_from_source_file(source_file)

    parsed = parse_token_dag(dag, source_path="/src/guarded-units.F90",
                             free_format=True)

    assert len(parsed.items) == 2
    choice, shared = parsed.items
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [alternative.items[0].name for alternative in choice.alternatives] == [
        "left", "right"]
    assert isinstance(choice.alternatives[0].items[0], Program)
    assert isinstance(shared, Subroutine)
    assert shared.name.lower() == "shared"


def test_in_unit_choice_is_reported_at_its_guarded_source_boundary():
    source = (
        "program sample\n"
        "#if FEATURE\ninteger :: amount\n"
        "#else\nreal :: amount\n#endif\n"
        "end program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/in-unit-choice.F90"))

    try:
        parse_token_dag(dag, source_path="/src/in-unit-choice.F90",
                        free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError("an in-unit choice was parsed as a closed unit")

    assert "/src/in-unit-choice.F90:" in message
    assert "under guard" in message
    assert "production is closed" in message


def test_step2_dag_is_the_step3_parser_input_and_keeps_guarded_syntax(tmp_path):
    source_path = tmp_path / "pipeline-guarded.F90"
    source_path.write_text(
        "#if FEATURE\n"
        "program left\nend program left\n"
        "#else\n"
        "program right\nend program right\n"
        "#endif\n"
        "subroutine shared\nend subroutine shared\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "test-source", "path": str(source_path), "flags": {
            "fixed_format": False,
        }, "external_macro_candidate_sets": []},
        [str(tmp_path)], "gfortran")
    dag_data = preproc_file["source_token_dag"]
    dag = source_token_dag_from_data(dag_data)

    parsed = _parse_file_worker({
        "id": "test-source",
        "source_path": str(source_path),
        "format": "free",
        "status": "ok",
        # This deliberately disagrees with the authoritative DAG. It must not
        # influence the parsed syntax.
        "preprocessed_text": "program wrong\nend program wrong\n",
        "source_token_dag": dag_data,
        "source_event_bundle": preproc_file["source_event_bundle"],
    })

    assert "wrong" not in str(parsed)
    assert parsed["status"] == "error"
    assert "R2 BoundProgram" in parsed["errors"][0]
    assert parsed["source_token_dag"] == dag_data
    assert parsed["source_program"]["record"] == "SourceProgram"
    syntax = parsed["guarded_syntax"]
    assert syntax["guard_domain"]["max_atoms"] == dag.guard_domain.max_atoms
    assert syntax["items"][0]["record"] == "GuardedSyntaxChoice"
    assert syntax["items"][0]["alternatives"][0]["items"][0]["name"].lower() == "left"
    assert syntax["items"][1]["name"].lower() == "shared"
