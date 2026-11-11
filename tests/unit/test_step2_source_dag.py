from src.hir.source_event_builder import source_token_dag_from_data
from src.steps import step2_preproc


def test_default_step2_main_emits_only_raw_source_dag(monkeypatch, tmp_path):
    source_path = tmp_path / "source-only.F90"
    source_path.write_text(
        "program source_only\nend program source_only\n",
        encoding="utf-8",
    )
    output = {}
    manifest = {"files": [{
        "id": "f001",
        "path": str(source_path),
        "flags": {},
        "external_macro_candidate_sets": [],
    }]}

    monkeypatch.setattr(step2_preproc, "setup_logging", lambda *_args: None)
    monkeypatch.setattr(step2_preproc, "read_json", lambda *_args: manifest)
    monkeypatch.setattr(
        step2_preproc, "write_json",
        lambda _work_dir, _name, value: output.update(value))
    monkeypatch.setattr(
        step2_preproc, "preprocess_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("legacy selected-text preprocessor was called")))
    monkeypatch.setattr(
        step2_preproc.branch_scope, "compiled_lines",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("build-selected line analysis was called")))
    monkeypatch.setattr(
        step2_preproc, "_active_macros",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("active build macro selection was called")))
    monkeypatch.setattr(
        "sys.argv", ["step2_preproc", "--work-dir", str(tmp_path)])

    step2_preproc.main()

    record = output["files"][0]
    assert set(record) == {
        "id", "source_path", "flags", "format", "source_event_bundle",
        "source_token_dag",
    }
    dag = source_token_dag_from_data(record["source_token_dag"])
    assert dag.items
