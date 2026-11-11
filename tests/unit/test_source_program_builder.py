"""SourceProgram construction and closed AST registry checks."""

from dataclasses import fields, is_dataclass

import pytest

import src.ast_nodes as ast_nodes
from src.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from src.hir.source_model import (
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY,
    SOURCE_AST_FIELD_REGISTRY,
    SourceChild,
    SourceChoice,
    SourceMappingValue,
    SourceScalarValue,
    SourceSyntaxClass,
    SourceUnitBodySyntax,
    SourceActual,
    ActualKeywordToken,
    ExpressionActual,
    NoActualKeyword,
    PercentValueActual,
)
from src.hir.source_program_builder import (
    build_source_program,
    source_program_from_data,
    source_program_to_data,
)
from src.parser.guarded import parse_token_dag


def _parse_source(text: str, source_path: str, *, include_text: dict[str, str] | None = None):
    include_text = include_text or {}
    bundle = build_source_event_bundle(
        text, source_path,
        lambda name, _including: f"/src/{name}" if name in include_text else None,
        lambda path: include_text.get(path.removeprefix("/src/")),
    )
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=source_path, free_format=True)
    return build_source_program(syntax, bundle, dag)


def test_sourceprogram_registry_covers_every_parser_ast_dataclass_field():
    discovered = {
        name: tuple(field.name for field in fields(value))
        for name, value in vars(ast_nodes).items()
        if isinstance(value, type) and is_dataclass(value)
        and value.__module__ == ast_nodes.__name__
    }
    registered = {
        syntax_class.value: field_names
        for syntax_class, field_names in SOURCE_AST_FIELD_REGISTRY.items()
    }

    assert registered == discovered
    assert {syntax_class.value for syntax_class in SourceSyntaxClass if syntax_class is not SourceSyntaxClass.GENERIC} == set(discovered)


def test_sourceprogram_preserves_root_choice_and_strict_round_trip():
    program = _parse_source(
        "#if FEATURE\nprogram left\nend program left\n#else\n"
        "program right\nend program right\n#endif\n",
        "/src/root.f90",
    )

    root_items = program.files[0].root_items
    assert len(root_items) == 1
    assert isinstance(root_items[0], SourceChoice)
    assert all(isinstance(root, SourceChild) for alt in root_items[0].alternatives for root in alt.items)
    restored = source_program_from_data(source_program_to_data(program))
    assert restored == program
    assert len(restored.nodes) == 2


def test_sourceprogram_keeps_repeated_include_origin_identity():
    program = _parse_source(
        '#include "unit.inc"\n#include "unit.inc"\n',
        "/src/root.F90",
        include_text={"unit.inc": "program repeated\nend program repeated\n"},
    )

    roots = next(source_file.root_items for source_file in program.files
                 if source_file.file_id.key == ("/src/unit.inc",))
    assert not next(source_file.root_items for source_file in program.files
                    if source_file.file_id.key == ("/src/root.F90",))
    assert len(roots) == 2
    root_nodes = [next(node for node in program.nodes if node.node_id == root.node_id)
                  for root in roots if isinstance(root, SourceChild)]
    assert len(root_nodes) == 2
    assert root_nodes[0].origin.file_id == root_nodes[1].origin.file_id
    assert root_nodes[0].origin.source_span == root_nodes[1].origin.source_span
    assert root_nodes[0].origin.expansion_id != root_nodes[1].origin.expansion_id
    assert root_nodes[0].node_id != root_nodes[1].node_id


def test_sourceprogram_cross_file_choice_is_owned_by_conditional_source_file():
    program = _parse_source(
        '#if FEATURE\n#include "left.inc"\n#else\n#include "right.inc"\n#endif\n',
        "/src/root.F90",
        include_text={
            "left.inc": "program left\nend program left\n",
            "right.inc": "program right\nend program right\n",
        },
    )
    root_file = next(source_file for source_file in program.files
                     if source_file.file_id.key == ("/src/root.F90",))
    assert len(root_file.root_items) == 1
    assert isinstance(root_file.root_items[0], SourceChoice)
    assert all(source_file.root_items == () for source_file in program.files
               if source_file.file_id != root_file.file_id)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_sourceprogram_codec_rejects_root_moved_to_wrong_file():
    from dataclasses import replace

    program = _parse_source(
        '#include "unit.inc"\n', "/src/root.F90",
        include_text={"unit.inc": "program included\nend program included\n"},
    )
    main_index = next(index for index, source_file in enumerate(program.files)
                      if source_file.file_id.key == ("/src/root.F90",))
    include_index = next(index for index, source_file in enumerate(program.files)
                         if source_file.file_id.key == ("/src/unit.inc",))
    files = list(program.files)
    main_file = files[main_index]
    include_file = files[include_index]
    files[main_index] = replace(main_file, root_items=include_file.root_items)
    files[include_index] = replace(include_file, root_items=())
    tampered = replace(program, files=tuple(files))

    with pytest.raises(ValueError, match="wrong source-file owner"):
        source_program_from_data(source_program_to_data(tampered))


def test_sourceprogram_rejects_unregistered_ast_dictionary_fields():
    from src.hir.source_program_builder import _syntax_fields

    with pytest.raises(ValueError, match="fields differ from registry"):
        _syntax_fields({"__type__": "Identifier", "line": 1, "surprise": "name"},
                       SourceSyntaxClass.IDENTIFIER)


def test_sourceprogram_codec_rejects_unregistered_record_fields():
    encoded = source_program_to_data(_parse_source(
        "program p\nend program p\n", "/src/closed.f90"))
    field_record = encoded["nodes"][0]["fields"][0]
    field_record["extra"] = "unregistered"

    with pytest.raises(ValueError, match="malformed SourceField"):
        source_program_from_data(encoded)


def test_registered_parser_dynamic_syntax_fields_are_preserved():
    program = _parse_source(
        "program p\nwrite(*,unknown=1) 2\ndo i=1,2\ncycle outer\n"
        "enddo\nend program p\n",
        "/src/dynamic-fields.f90",
    )
    by_class = {node.syntax_class: node for node in program.nodes}
    io_statement = by_class[SourceSyntaxClass.IOSTATEMENT]
    dynamic_specifiers = next(field for field in io_statement.fields
                              if field.field_key == ("dynamic_specifiers",))
    assert isinstance(dynamic_specifiers.items[0], SourceMappingValue)
    ast_node = by_class[SourceSyntaxClass.ASTNODE]
    loop_name = next(field for field in ast_node.fields
                     if field.field_key == ("loop_name",))
    assert isinstance(loop_name.items[0], SourceScalarValue)
    assert loop_name.items[0].value == "outer"
    assert set(SOURCE_AST_DYNAMIC_FIELD_REGISTRY) == {
        SourceSyntaxClass.ASTNODE, SourceSyntaxClass.IOSTATEMENT,
    }


def test_sourceprogram_projects_unit_specification_and_execution_in_source_order():
    program = _parse_source(
        "program phases\ninteger :: value\nvalue = 1\ncontains\n"
        "subroutine inner()\nend subroutine inner\nend program phases\n",
        "/src/phases.f90",
    )
    root = program.files[0].root_items[0]
    unit = next(node for node in program.nodes if node.node_id == root.node_id)
    body_field = next(field for field in unit.fields if field.field_key == ("body",))
    body = body_field.items[0]
    assert isinstance(body, SourceUnitBodySyntax)
    assert len(body.specification_items) == 1
    assert len(body.execution_items) == 1
    assert len(body.contained_units) == 1
    assert [item.phase.value for item in body.source_order] == [
        "specification", "execution", "contained_unit",
    ]
    child_classes = {node.node_id: node.syntax_class for node in program.nodes}
    assert child_classes[body.specification_items[0].node_id] is SourceSyntaxClass.DECLARATION
    assert child_classes[body.execution_items[0].node_id] is SourceSyntaxClass.ASSIGNMENT


def test_call_actual_projection_owns_keyword_and_percent_value_syntax():
    program = _parse_source(
        "program actuals\ncall worker(first, Key=second, third=%VAL(fourth))\n"
        "result = factory(input, Name=other)\n"
        "end program actuals\n",
        "/src/actuals.f90",
    )
    call_node = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.CALL)
    actual_field = next(field for field in call_node.fields
                        if field.field_key == ("actuals",))
    actuals = actual_field.items[0].items
    assert len(actuals) == 3
    assert all(isinstance(actual, SourceActual) for actual in actuals)
    assert [actual.source_ordinal for actual in actuals] == [0, 1, 2]
    assert isinstance(actuals[0].value, ExpressionActual)
    assert isinstance(actuals[0].keyword, NoActualKeyword)
    assert isinstance(actuals[1].keyword, ActualKeywordToken)
    assert actuals[1].keyword.spelling == "Key"
    assert isinstance(actuals[1].value, ExpressionActual)
    assert isinstance(actuals[2].value, PercentValueActual)
    assert actuals[2].value.expression_node != actuals[2].actual_id
    assert actuals[2].actual_id.origin == actuals[2].value.introducer_origin
    assert isinstance(actuals[2].keyword, ActualKeywordToken)
    assert actuals[2].keyword.spelling == "third"
    by_id = {node.node_id: node for node in program.nodes}
    def identifier_name(actual: SourceActual) -> str:
        expression = by_id[actual.value.expression_node]
        name_field = next(field for field in expression.fields
                          if field.field_key == ("name",))
        return name_field.items[0].value
    assert [identifier_name(actual) for actual in actuals] == [
        "first", "second", "fourth",
    ]
    assert not {"args", "keyword_args", "paren_args", "by_val_args"} & {
        field.field_key[0] for field in call_node.fields
    }
    function_call = next(node for node in program.nodes
                         if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL)
    function_actual_field = next(field for field in function_call.fields
                                 if field.field_key == ("actuals",))
    function_actuals = function_actual_field.items[0].items
    assert len(function_actuals) == 2
    assert isinstance(function_actuals[1].keyword, ActualKeywordToken)
    assert function_actuals[1].keyword.spelling == "Name"
    assert not {"args", "keyword_args", "paren_args"} & {
        field.field_key[0] for field in function_call.fields
    }
    restored = source_program_from_data(source_program_to_data(program))
    assert restored == program


def test_step3_publishes_typed_source_program_for_guarded_default_input(tmp_path):
    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded.f90"
    source_path.write_text(
        "#if FEATURE\nprogram left\nend program left\n#else\n"
        "program right\nend program right\n#endif\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "guarded", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc_file)

    assert result["status"] == "error"
    assert result["units"] == []
    assert result["source_model_required"] is True
    assert result["source_program"]["record"] == "SourceProgram"
    decoded = source_program_from_data(result["source_program"])
    assert isinstance(decoded.files[0].root_items[0], SourceChoice)
