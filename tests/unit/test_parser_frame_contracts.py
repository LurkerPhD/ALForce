"""Parser frames reject state that cannot be resumed with typed syntax."""

from dataclasses import replace

import pytest

from alforce.parser.production_machine import (
    ActivationAnchor,
    CallSiteID,
    ExpressionFrame,
    ExpressionListFrame,
    ExpressionListPhase,
    ExpressionPhase,
    FrameIdentity,
    IfConstructFrame,
    IfConstructPhase,
    MachineScopeRef,
    ParserScopeKind,
    ParserScopeTable,
    PrimaryFrame,
    PrimaryPhase,
    ProductionID,
    TypeSpecFrame,
    TypeSpecPhase,
)
from alforce.parser.production_values import SyntaxScalar


_FRAME_SPECS = {
    ExpressionFrame: (ProductionID.PARSE_EXPRESSION, ExpressionPhase.ENTER, (False, 0)),
    ExpressionListFrame: (ProductionID.PARSE_EXPRESSION_LIST, ExpressionListPhase.ENTER, (False, True, 0)),
    PrimaryFrame: (ProductionID.PARSE_PRIMARY, PrimaryPhase.ENTER, (False, 0)),
    TypeSpecFrame: (ProductionID.PARSE_TYPE_SPEC_TOKENS, TypeSpecPhase.ENTER, ()),
    IfConstructFrame: (ProductionID.PARSE_IF_CONSTRUCT, IfConstructPhase.ENTER, ()),
}


def _frame(frame_type, production=None):
    expected, phase, flags = _FRAME_SPECS[frame_type]
    source_scope = MachineScopeRef(None, "frame-contract.f90", 0)
    anchor = ActivationAnchor(None, ("file", "frame-contract.f90"))
    scope = ParserScopeTable(source_scope).intern(None, ParserScopeKind.FILE, anchor)
    identity = FrameIdentity(production or expected, anchor, scope, None, CallSiteID.ROOT, ("frame",))
    return frame_type(identity, phase, *flags)


@pytest.mark.parametrize("frame_type", _FRAME_SPECS)
def test_frame_rejects_activation_from_another_production(frame_type):
    with pytest.raises(ValueError, match="identity"):
        _frame(frame_type, ProductionID.PARSE_LITERAL)


@pytest.mark.parametrize(
    "frame_type,field,value,error,message",
    [
        (ExpressionFrame, "phase", "enter", TypeError, "expression phase must be registered"),
        (ExpressionFrame, "stop_at_logical", 1, TypeError, "concrete grammar control"),
        (ExpressionFrame, "min_precedence", -1, ValueError, "precedence must be non-negative"),
        (ExpressionFrame, "left", 3, TypeError, "left value is not typed syntax"),
        (ExpressionFrame, "operator", "+", TypeError, "operator must retain its typed token"),
        (ExpressionFrame, "member_punctuation", (",",), TypeError, "punctuation must retain typed"),
        (ExpressionFrame, "member_pending_keyword", "n", TypeError, "keyword must retain"),
        (ExpressionFrame, "member_indices", (1,), TypeError, "indices must retain typed syntax"),
        (ExpressionFrame, "substring_colon", ":", TypeError, "punctuation must retain typed"),
        (ExpressionFrame, "substring_start", 2, TypeError, "bounds must retain typed syntax"),
        (ExpressionFrame, "right_min_precedence", -1, ValueError, "right precedence must be non-negative"),
        (PrimaryFrame, "actuals", (SyntaxScalar(1),), TypeError, "immutable typed result tuple"),
        (PrimaryFrame, "range_step", 2, TypeError, "range bounds must retain typed syntax"),
        (PrimaryFrame, "array_close_spelling", ")", ValueError, "close spelling is not registered"),
        (PrimaryFrame, "array_type_checked", 1, TypeError, "type-spec state must be concrete"),
        (PrimaryFrame, "array_type_tokens", ("INTEGER",), TypeError, "type-spec tokens must retain"),
        (PrimaryFrame, "name_consumed", 1, ValueError, "cursor is outside its frozen token parts"),
        (PrimaryFrame, "implied_do_var", "i", TypeError, "control variable must retain typed name"),
        (PrimaryFrame, "implied_do_step", 2, TypeError, "control values must retain typed syntax"),
        (PrimaryFrame, "implied_do_equals_pending", 1, TypeError, "step parser state must be concrete"),
        (ExpressionListFrame, "stop_at_return_depth", None, TypeError, "choice bounds must be integers"),
        (ExpressionListFrame, "keyword_offset", -1, ValueError, "keyword offset must be non-negative"),
        (ExpressionListFrame, "items", (SyntaxScalar(1),), TypeError, "items must retain typed actual results"),
        (ExpressionListFrame, "range_step_colon", ":", TypeError, "range separators must retain source tokens"),
        (TypeSpecFrame, "base_tokens", ("TYPE",), TypeError, "base must retain typed source tokens"),
        (TypeSpecFrame, "selector", SyntaxScalar(4), TypeError, "selector must retain a typed selector result"),
        (TypeSpecFrame, "parameter_items", [SyntaxScalar(4)], TypeError, "retain immutable source syntax"),
        (TypeSpecFrame, "parameter_keyword", "LEN", TypeError, "keyword must retain source name syntax"),
        (IfConstructFrame, "arith_labels", (10, True, 20), TypeError, "arith_labels must be integer tuple"),
        (IfConstructFrame, "then_body", ({"condition": True},), TypeError, "body must retain typed syntax"),
        (IfConstructFrame, "elseif_branches", ((SyntaxScalar(True), []),), TypeError, "branch must retain typed"),
        (IfConstructFrame, "endif_label", -1, ValueError, "endif_label must be non-negative"),
    ],
    ids=lambda value: value if isinstance(value, str) and " " not in value else None,
)
def test_frame_rejects_untyped_or_inconsistent_resume_state(frame_type, field, value, error, message):
    frame = _frame(frame_type)
    with pytest.raises(error, match=message):
        replace(frame, **{field: value})
