"""Macro field-choice proofs must survive checkpoint mutation independently."""

from copy import deepcopy
from dataclasses import fields, replace
import json

import pytest

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import SourceID
from alforce.hir.source_event_builder import (
    build_source_event_bundle, external_macro_candidates_from_operation_sets,
    source_token_dag_from_data, source_token_dag_to_data, token_dag_from_source_bundle,
)
from alforce.hir.source_model import (
    MacroEpochID, MacroEpochSnapshot, MacroExpansionArmID, SourceFieldValueChoice,
    SourceMacroInvocation, SourceMacroInvocationRoot, SourceIncludeEvent, SourceSyntaxClass, SourceTextEvent,
    SourceTokenProducerKind, source_field_value_choice_path, source_dummy_argument_path,
)
from alforce.hir.source_macro_provenance import (
    canonical_normalized_dag, origin_matches_epoch, validate_macro_invocations,
)
from alforce.hir.source_program_builder import (
    build_source_program, source_program_from_data, source_program_to_data,
)
from alforce.parser.guarded import parse_token_dag


_DEFINITIONS = (
    "#if ABI_A\n#define D left\n#else\n#define D right\n#endif\n"
)


def _build(source, *, operation_sets=None, complete=False, includes=None):
    path = "/src/macro-provenance.F90"
    arena = GuardArena()
    candidates = external_macro_candidates_from_operation_sets(
        SourceID((path,)), operation_sets, arena,
        candidate_universe_complete=complete) if operation_sets is not None else ()
    includes = includes or {}
    bundle = build_source_event_bundle(
        source, path, lambda name, _path: f"/src/{name}" if name in includes else None,
        lambda path: includes.get(path.removeprefix("/src/")),
        candidates, arena, complete)
    dag = token_dag_from_source_bundle(bundle)
    assert source_token_dag_from_data(source_token_dag_to_data(dag)) == dag
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(program)) == program
    return program, dag


def _shared(data, ref):
    return data["checkpoint"]["records"][ref["index"]]


def _records(value, name):
    if isinstance(value, dict):
        if value.get("record") == name:
            yield value
        for item in value.values():
            yield from _records(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from _records(item, name)


def _thaw(value):
    return [_thaw(item) for item in value] if isinstance(value, tuple) else value


def _rekey(choice, guard):
    choice["source_guard"]["expression_key"] = _thaw(guard.expression_key)
    choice["node_id"]["structural_path"] = list(source_field_value_choice_path(
        tuple(choice["continuation_key"]), guard))


def _params(program):
    node = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.SUBROUTINE)
    return next(field.items for field in node.fields if field.field_key == ("params",))


def test_macro_invocation_domain_comes_from_source_event_and_elided_parent():
    program, dag = _build(
        _DEFINITIONS + "#define OUT D\n#if EXTRA\n"
        "subroutine worker(OUT)\nend subroutine worker\n#endif\n")
    assert len(program.macro_invocations) == 2
    outer, inner = program.macro_invocations
    assert outer.macro_name == "OUT"
    assert inner.macro_name == "D"
    assert isinstance(outer.context, SourceMacroInvocationRoot)
    assert isinstance(inner.context, MacroExpansionArmID)
    assert inner.context.macro_name == "OUT"
    choice = next(value for value in _params(program)
                  if isinstance(value, SourceFieldValueChoice))
    arena = GuardArena.from_snapshot(program.guard_domain)
    assert arena.equivalent(choice.source_guard, arena.true()) is Proof.NO
    assert program.macro_invocations is dag.macro_invocations


def test_nested_parent_arms_and_additional_inherited_domains_are_exact():
    program, _dag = _build(
        _DEFINITIONS + "#if OUTER\n#define OUT D\n#else\n"
        "#define OUT last\n#endif\n#if EXTRA\n"
        "subroutine worker(OUT)\nend subroutine worker\n#endif\n")
    choices = list(_records(source_program_to_data(program), "SourceFieldValueChoice"))
    assert len(choices) == 2
    assert len(program.macro_invocations) == 2
    assert isinstance(program.macro_invocations[1].context, MacroExpansionArmID)


def test_macro_epoch_define_undef_redefine_and_include_order():
    program, _dag = _build(
        "#define D old\n#undef D\n#include \"defs.inc\"\n"
        "subroutine first(D)\nend subroutine first\n"
        "#undef D\n#define D tail\n"
        "subroutine second(D)\nend subroutine second\n",
        includes={"defs.inc": _DEFINITIONS})
    calls = [record for record in program.macro_invocations if record.macro_name == "D"]
    assert len(calls) == 2
    assert calls[0].invocation_origin != calls[1].invocation_origin
    encoded = source_program_to_data(program)
    # Change the token, its event and retained invocation to the earlier valid
    # epoch together. The ordered source-event proof must still reject it.
    earlier = deepcopy(encoded["macro_epochs"][0]["epoch_id"])
    for event in _records(encoded, "SourceEvent"):
        if any(token["origin"] == source_program_to_data(program)["macro_invocations"][-1]["invocation_origin"]
               for token in (_shared(encoded, ref) for ref in event.get("payload", {}).get("tokens", []))):
            event["macro_epoch"] = deepcopy(earlier)
            for token in (_shared(encoded, ref) for ref in event["payload"]["tokens"]):
                token["macro_epoch"] = deepcopy(earlier)
    with pytest.raises(ValueError, match="incorrect ordered epoch"):
        source_program_from_data(encoded)


@pytest.mark.parametrize("complete", [False, True])
def test_external_candidates_and_uncovered_input_domain_keep_their_binding_ordinal(complete):
    program, _dag = _build(
        "subroutine worker(D)\nend subroutine worker\n",
        operation_sets=(("-DD=left",), ("-DD=right",)), complete=complete)
    choice = next(value for value in _params(program)
                  if isinstance(value, SourceFieldValueChoice))
    assert len(choice.alternatives) == (2 if complete else 3)
    assert [arm.arm_id.alternative_ordinal for arm in choice.alternatives] == list(
        range(len(choice.alternatives)))


def test_function_macro_invocation_and_uncalled_function_binding_ordinals():
    called, _dag = _build(
        "#if ABI_A\n#define D(x) x\n#else\n#define D(x) right\n#endif\n"
        "subroutine worker(D(left))\nend subroutine worker\n")
    assert len(next(item for item in _params(called)
                    if isinstance(item, SourceFieldValueChoice)).alternatives) == 2
    uncalled, _dag = _build(
        "#if ABI_A\n#define D(x) x\n#elif ABI_B\n#define D left\n#else\n#define D right\n#endif\n"
        "subroutine worker(D)\nend subroutine worker\n")
    choice = next(item for item in _params(uncalled)
                  if isinstance(item, SourceFieldValueChoice))
    assert [arm.arm_id.alternative_ordinal for arm in choice.alternatives] == [1, 2]


@pytest.mark.parametrize("mutation", ["shrink", "node_and_choice_shrink", "delete", "swap", "reorder", "continuation", "epoch", "invocation", "missing_evidence"])
def test_macro_choice_codec_rejects_synchronized_forgery(mutation):
    program, _dag = _build(_DEFINITIONS + "subroutine worker(D)\nend subroutine worker\n")
    data = source_program_to_data(program)
    choice = next(_records(data, "SourceFieldValueChoice"))
    arena = GuardArena.from_snapshot(program.guard_domain)
    original = next(item for item in _params(program) if isinstance(item, SourceFieldValueChoice))
    if mutation in ("shrink", "node_and_choice_shrink"):
        restriction = arena.atom(("mutation",), (), ("narrow",))
        guards = tuple(arena.and_(arm.guard, restriction) for arm in original.alternatives)
        for arm, guard in zip(choice["alternatives"], guards, strict=True):
            arm["guard"]["expression_key"] = _thaw(guard.expression_key)
        _rekey(choice, arena.or_(*guards))
        if mutation == "node_and_choice_shrink":
            node = next(node for node in data["nodes"]
                        if node["syntax_class"]["value"] == "Subroutine")
            node["source_guard"]["expression_key"] = _thaw(arena.or_(*guards).expression_key)
    elif mutation == "delete":
        choice["alternatives"].pop()
        _rekey(choice, original.alternatives[0].guard)
    elif mutation == "swap":
        left, right = choice["alternatives"]
        left["arm_id"], right["arm_id"] = right["arm_id"], left["arm_id"]
    elif mutation == "reorder":
        choice["alternatives"].reverse()
    elif mutation == "continuation":
        choice["continuation_key"].append("forged")
        _rekey(choice, original.source_guard)
    elif mutation == "epoch":
        for arm in choice["alternatives"]:
            arm["arm_id"]["macro_epoch"] = deepcopy(data["macro_epochs"][0]["epoch_id"])
    elif mutation == "invocation":
        for arm in choice["alternatives"]:
            arm["arm_id"]["macro_name"] = "OTHER"
    else:
        data["macro_invocations"] = []
    with pytest.raises(ValueError, match="canonical epoch|independent invocation|independent syntax context|continuation differs|independent source provenance"):
        source_program_from_data(data)


@pytest.mark.parametrize("mutation", ["self_cycle", "two_cycle", "duplicate", "conflict", "offset", "token", "epoch_binding"])
def test_macro_invocation_codec_rejects_bad_evidence_graph(mutation):
    program, _dag = _build(
        _DEFINITIONS + "#define OUT D\nsubroutine worker(OUT)\nend subroutine worker\n")
    data = source_program_to_data(program)
    outer, inner = data["macro_invocations"]
    if mutation == "self_cycle":
        inner["context"]["invocation_origin"] = deepcopy(inner["invocation_origin"])
        inner["context"]["macro_name"] = "D"
    elif mutation == "two_cycle":
        outer["context"] = deepcopy(inner["context"])
        outer["context"]["invocation_origin"] = deepcopy(inner["invocation_origin"])
        outer["context"]["macro_name"] = "D"
    elif mutation in ("duplicate", "conflict"):
        extra = deepcopy(inner)
        if mutation == "conflict":
            extra["token_offset"] += 1
        data["macro_invocations"].append(extra)
    elif mutation == "offset":
        inner["token_offset"] += 1
    elif mutation == "token":
        inner["macro_name"] = "OTHER"
    else:
        slot = _shared(data, data["macro_epochs"][-1]["updates"][-1])
        binding = _shared(data, slot["bindings"][0])
        binding["guard"]["expression_key"] = ["bool", 0]
    with pytest.raises(ValueError, match="macro invocation|macro provenance|macro epoch"):
        source_program_from_data(data)


def test_sequential_macro_evidence_uses_offsets_and_linear_checkpoint_storage():
    def make(count):
        definitions = "".join(
            f"#if SLOT_{i}\n#define D{i} left{i}\n#else\n#define D{i} right{i}\n#endif\n"
            for i in range(count))
        return _build(definitions + "subroutine worker(" + ", ".join(
            f"D{i}" for i in range(count)) + ")\nend subroutine worker\n")
    sizes = []
    for count in (3, 6):
        program, dag = make(count)
        assert len(program.macro_invocations) == count
        assert all(isinstance(item.context, SourceMacroInvocationRoot)
                   for item in program.macro_invocations)
        assert tuple(field.name for field in fields(program.macro_invocations[0])) == (
            "invocation_origin", "macro_name", "context", "token_offset")
        assert len({item.token_offset for item in program.macro_invocations}) == count
        encoded = source_program_to_data(program)["macro_invocations"]
        sizes.append(len(json.dumps(encoded)))
        assert dag.macro_invocations is program.macro_invocations
    assert sizes[1] < sizes[0] * 2.1


def test_macro_epoch_order_keeps_repeated_and_conditional_include_expansions():
    program, _dag = _build(
        '#include "defs.inc"\n#undef D\n#if INCLUDE_AGAIN\n'
        '#include "defs.inc"\n#else\n#define D other\n#endif\n'
        'subroutine worker(D)\nend subroutine worker\n',
        includes={"defs.inc": _DEFINITIONS})
    included = next(file for file in program.files if file.file_id.key == ("/src/defs.inc",))
    assert len({origin.expansion_id for origin in included.origins}) == 2
    assert len(program.macro_invocations) == 1


def test_nested_function_macro_replacement_is_reconstructed_from_actual_tokens():
    program, _dag = _build(
        _DEFINITIONS + "#define WRAP(x) x\n#define OUT WRAP(D)\n"
        "subroutine worker(OUT)\nend subroutine worker\n")
    assert [record.macro_name for record in program.macro_invocations] == ["OUT", "WRAP", "D"]
    data = source_program_to_data(program)
    data["macro_invocations"][-1]["context"]["alternative_ordinal"] = 99
    with pytest.raises(ValueError, match="rescan-capable parent"):
        source_program_from_data(data)


def test_body_macro_choice_uses_the_same_independent_provenance_validator():
    program, _dag = _build(
        "#if ABI_A\n#define ACT print *, 1\n#else\n#define ACT print *, 2\n#endif\n"
        "program worker\nACT\nend program worker\n")
    data = source_program_to_data(program)
    choices = [choice for choice in _records(data, "SourceChoice")
               if choice["alternatives"]
               and choice["alternatives"][0]["arm_id"]["record"] == "MacroExpansionArmID"]
    assert choices
    for choice in choices:
        choice["alternatives"].pop()
        choice["source_guard"] = deepcopy(choice["alternatives"][0]["guard"])
    with pytest.raises(ValueError, match="canonical epoch bindings"):
        source_program_from_data(data)


def test_codec_rejects_detaching_macro_choice_nodes_from_trusted_roots():
    program, _dag = _build(_DEFINITIONS + "subroutine worker(D)\nend subroutine worker\n")
    data = source_program_to_data(program)
    for file in data["files"]:
        file["root_items"] = []
    with pytest.raises(ValueError, match="outside independent syntax roots"):
        source_program_from_data(data)


@pytest.mark.parametrize("location", ["ordinary", "macro_arm", "nested_macro_arm", "shared_suffix"])
def test_codec_rejects_dummy_slot_guard_changed_with_its_identity(location):
    sources = {
        "ordinary": "subroutine worker(common)\nend subroutine worker\n",
        "macro_arm": _DEFINITIONS + "subroutine worker(D)\nend subroutine worker\n",
        "nested_macro_arm": (_DEFINITIONS +
            "#if OUTER\n#define OUT D\n#else\n#define OUT last\n#endif\n"
            "subroutine worker(OUT)\nend subroutine worker\n"),
        "shared_suffix": _DEFINITIONS + "subroutine worker(before,D,after)\nend subroutine worker\n",
    }
    program, _dag = _build(sources[location])
    data = source_program_to_data(program)
    slots = list(_records(data, "SourceDummyArgument"))
    slot = slots[-1] if location == "shared_suffix" else slots[0]
    arena = GuardArena.from_snapshot(program.guard_domain)
    narrowed = arena.atom(("probe",), (), ("narrow",))
    slot["source_guard"]["expression_key"] = _thaw(narrowed.expression_key)
    slot["node_id"]["structural_path"] = list(source_dummy_argument_path(
        slot["node_id"]["structural_path"][1], narrowed))
    with pytest.raises(ValueError, match="dummy argument guard differs from its independent syntax context"):
        source_program_from_data(data)


def test_source_actual_expression_guard_is_checked_in_its_trusted_arm_context():
    program, _dag = _build(
        "#if ABI_A\n#define ACT call consume(7)\n#else\n#define ACT call consume(8)\n#endif\n"
        "program worker\nACT\nend program worker\n")
    data = source_program_to_data(program)
    actual = next(_records(data, "SourceActual"))
    expression = next(node for node in data["nodes"]
                      if node["node_id"] == actual["value"]["expression_node"])
    arena = GuardArena.from_snapshot(program.guard_domain)
    narrowed = arena.atom(("probe",), (), ("actual-narrow",))
    expression["source_guard"]["expression_key"] = _thaw(narrowed.expression_key)
    with pytest.raises(ValueError):
        source_program_from_data(data)


def test_external_macro_set_identity_attests_owner_and_operations():
    program, _dag = _build(
        "subroutine worker(D)\nend subroutine worker\n",
        operation_sets=(("-DD=left",),),
    )
    environment = program.files[0].events[0].payload
    candidate, = environment.candidates
    candidate_set, = environment.candidate_sets
    assert candidate.candidate_set_id == candidate_set.candidate_set_id
    assert candidate_set.operations == ("-DD=left",)

    foreign = SourceID(("other-translation",))
    with pytest.raises(ValueError, match="candidate-set identity has a different SourceID"):
        replace(candidate_set, source_id=foreign)
    with pytest.raises(ValueError, match="identity does not match its operations"):
        replace(candidate_set, operations=("-DD=right",))
    with pytest.raises(ValueError, match="candidate and candidate set have different SourceID"):
        replace(candidate, candidate_id=replace(candidate.candidate_id, source_id=foreign))
    with pytest.raises(ValueError, match="macro candidate operations differ from its set identity"):
        replace(candidate, candidate_set_operations=("-DD=right",))


def test_external_macro_environment_rejects_inconsistent_candidate_sets():
    program, _dag = _build(
        "subroutine worker(D)\nend subroutine worker\n",
        operation_sets=(("-DD=left",),),
    )
    environment = program.files[0].events[0].payload
    candidate, = environment.candidates
    candidate_set, = environment.candidate_sets

    with pytest.raises(ValueError, match="duplicate external macro candidate-set identity"):
        replace(environment, candidate_sets=(candidate_set, candidate_set))
    with pytest.raises(ValueError, match="completeness disagrees with its environment"):
        replace(environment, candidate_universe_complete=True)
    with pytest.raises(ValueError, match="has no candidate-set record"):
        replace(environment, candidate_sets=())
    with pytest.raises(ValueError, match="macro candidate disagrees with its candidate-set record"):
        replace(environment, candidates=(replace(candidate, source_digest="foreign-digest"),))


@pytest.mark.parametrize(
    "change,message",
    [
        ("fpp", "invalid effective configuration"),
        ("producer", "direct-file source normalization requires exactly one file"),
        ("owner", "replay differs from its independent owner"),
    ],
)
def test_normalization_replay_requires_matching_configuration_and_owner(change, message):
    _, dag = _build(
        'program p\n#include "defs.inc"\nend program p\n',
        includes={"defs.inc": "integer :: value\n"},
    )
    bundle, normalization = dag.source_bundle, dag.normalization
    if change == "fpp":
        normalization = replace(normalization, fpp=1)
    elif change == "producer":
        normalization = replace(normalization, producer=SourceTokenProducerKind.DIRECT_FILE)
    else:
        bundle = replace(bundle, files=(bundle.files[0],), source_id=SourceID(("foreign",)))
        normalization = replace(normalization, producer=SourceTokenProducerKind.DIRECT_FILE)

    with pytest.raises(ValueError, match=message):
        canonical_normalized_dag(bundle, normalization)


@pytest.mark.parametrize(
    "mutation,message",
    [
        ("drop_parent", "no independent source evidence"),
        ("foreign_root", "no source text event"),
        ("invalid_context", "invalid source context"),
    ],
)
def test_macro_provenance_rejects_invalid_context_at_the_validation_boundary(mutation, message):
    _, dag = _build("#define OUT INNER\n#define INNER 5\nprogram p\nprint *, OUT\nend program p\n")
    bundle = dag.source_bundle
    first, nested = dag.macro_invocations
    if mutation == "drop_parent":
        invocations = (nested,)
    elif mutation == "foreign_root":
        origin = bundle.files[0].events[0].origin
        invocations = (replace(first, context=SourceMacroInvocationRoot(origin)),)
    else:
        invocations = (replace(first, context="unregistered"),)
    arena = GuardArena.from_snapshot(bundle.guard_domain)

    with pytest.raises(ValueError, match=message):
        validate_macro_invocations(bundle.files, bundle.macro_epochs, invocations, arena)


@pytest.mark.parametrize(
    "token_name,message",
    [
        ("worker", "no canonical epoch binding"),
        ("FUNC", "no applicable canonical binding"),
    ],
)
def test_macro_provenance_requires_a_binding_that_really_expands(token_name, message):
    _, dag = _build("#define FUNC(x) x\nsubroutine worker(FUNC)\nend subroutine worker\n")
    bundle = dag.source_bundle
    event = next(event for event in bundle.files[0].events
                 if isinstance(event.payload, SourceTextEvent)
                 and {"worker", "FUNC"} <= {token.spelling for token in event.payload.tokens})
    offset, token = next((index, token) for index, token in enumerate(event.payload.tokens)
                         if token.spelling == token_name)
    spurious = SourceMacroInvocation(token.origin, token.spelling, SourceMacroInvocationRoot(event.origin), offset)
    arena = GuardArena.from_snapshot(bundle.guard_domain)

    with pytest.raises(ValueError, match=message):
        validate_macro_invocations(bundle.files, bundle.macro_epochs, (spurious,), arena)


@pytest.mark.parametrize(
    "mutation,message",
    [
        ("source_file", "repeats a source file"),
        ("environment", "repeats its environment"),
        ("epoch", "epoch inventory differs from ordered source events"),
    ],
)
def test_macro_provenance_checks_physical_file_and_epoch_inventories(mutation, message):
    _, dag = _build("program p\nend program p\n")
    bundle = dag.source_bundle
    file, = bundle.files
    epochs = bundle.macro_epochs
    files = bundle.files
    if mutation == "source_file":
        files = (file, file)
    elif mutation == "environment":
        files = (replace(file, events=(*file.events, file.events[0])),)
    else:
        extra = MacroEpochID(file.events[-1].origin, epochs[-1].epoch_id.anchor)
        epochs = (*epochs, MacroEpochSnapshot(extra, ()))
    arena = GuardArena.from_snapshot(bundle.guard_domain)

    with pytest.raises(ValueError, match=message):
        validate_macro_invocations(files, epochs, (), arena)


def test_macro_provenance_keeps_only_bindings_visible_under_use_guard():
    program, dag = _build(
        "#define D old\n#if FEATURE\n#define D new\n"
        "subroutine worker(D)\nend subroutine worker\n#endif\n",
    )
    bundle = dag.source_bundle
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    inv, = dag.macro_invocations
    context_event = next(event for event in bundle.files[0].events
                         if event.origin == inv.context.event_origin)

    proven = validate_macro_invocations(bundle.files, bundle.macro_epochs, (inv,), arena)

    alternatives, = proven.values()
    (arm, active_guard), = alternatives.items()
    assert arm.macro_name == "D" and arm.alternative_ordinal == 1
    assert arena.equivalent(active_guard, context_event.guard) is Proof.YES
    dummy, = _params(program)
    assert [token.spelling for token in dummy.source_tokens] == ["new"]


def test_comment_subspan_has_the_epoch_of_its_coalesced_source_token():
    _, dag = _build("#define D 1\nprogram p\n! label kept verbatim\nend program p\n")
    bundle = dag.source_bundle
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    current, initial = bundle.macro_epochs[-1].epoch_id, bundle.macro_epochs[0].epoch_id
    comment = next(token for event in bundle.files[0].events
                   if isinstance(event.payload, SourceTextEvent)
                   for token in event.payload.tokens if token.spelling == "label")
    token_epochs = {}
    spans = {}
    validate_macro_invocations(bundle.files, bundle.macro_epochs, (), arena, token_epochs, spans)
    span = comment.origin.source_span
    subspan = replace(comment.origin, source_span=replace(span, start_column=4, end_column=7))
    crosses_line = replace(subspan, source_span=replace(subspan.source_span, end_line=span.start_line + 1))

    assert token_epochs[comment.origin] == current
    assert origin_matches_epoch(subspan, current, token_epochs, spans)
    assert not origin_matches_epoch(subspan, initial, token_epochs, spans)
    assert not origin_matches_epoch(crosses_line, current, token_epochs, spans)
    assert not origin_matches_epoch(subspan, current, token_epochs)


def test_macro_provenance_rejects_include_that_reenters_its_active_expansion():
    _, dag = _build(
        'program p\n#include "defs.inc"\nend program p\n',
        includes={"defs.inc": '#include "item.inc"\n', "item.inc": "integer :: value\n"},
    )
    bundle = dag.source_bundle
    root, child, leaf = bundle.files
    include = next(event for event in child.events if isinstance(event.payload, SourceIncludeEvent))
    reentry = replace(
        include.payload, included_file=child.file_id, expansion_id=include.origin.expansion_id,
    )
    rewritten_child = replace(child, events=tuple(
        replace(event, payload=reentry) if event is include else event
        for event in child.events
    ))
    arena = GuardArena.from_snapshot(bundle.guard_domain)

    with pytest.raises(ValueError, match="macro source evidence contains an include cycle"):
        validate_macro_invocations((root, rewritten_child, leaf), bundle.macro_epochs, (), arena)
