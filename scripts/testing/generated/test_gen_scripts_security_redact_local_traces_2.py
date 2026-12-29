"""Unit tests of `scripts/security/redact-local-traces.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 54e9f398ac and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import hashlib
import importlib.util
import pathlib
import pytest
import stat
import sys
import tempfile
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "../../security/redact-local-traces.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_redact_local_traces", SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()


@pytest.fixture(autouse=True)
def _module_as_loaded():
    """What a test replaces in the module does not outlive the test."""
    before = dict(vars(mod))
    yield
    vars(mod).clear()
    vars(mod).update(before)


def _can_symlink():
    with tempfile.TemporaryDirectory() as folder:
        try:
            (Path(folder) / "link").symlink_to(folder)
        except OSError:
            return False
    return True


needs_symlinks = pytest.mark.skipif(not _can_symlink(), reason="symbolic links are refused here")


# _hash_forms: 8 of 10 modified versions detected
@pytest.fixture
def forms():
    return mod._hash_forms


def test_hash_forms_shell_style_split(forms):
    assert forms("abc#def") == ["abc#def", "abc"]


def test_hash_forms_three_way_split_on_later_separator(forms):
    assert forms("a#b # c") == ["a#b # c", "a#b", "a"]
    assert forms("a#b # c#d") == ["a#b # c#d", "a#b", "a"]


# _overlap: 5 of 5 modified versions detected
@pytest.fixture
def base(tmp_path):
    return tmp_path / "a" / "b"


def test_overlap_different_directories_same_parent(base):
    other = base.parent / "c"
    assert mod._overlap(base, other) is False


def test_overlap_file_inside_parent_directory(base):
    parent = base.parent
    assert mod._overlap(parent / "file.txt", parent) is True


# check_side_dir: 5 of 8 modified versions detected
def test_rejects_nonempty_dir(tmp_path):
    side = tmp_path / "side"
    side.mkdir(parents=True, exist_ok=True)
    (side / "junk").write_text("x")
    with pytest.raises(Exception) as exc:
        mod.check_side_dir(str(side), [], "sauvegarde")
    assert str(exc.value) == (
        "sauvegarde : "
        f"{side} n'est pas vide — un passage, un dossier"
    )


def test_rejects_overlap_with_target(tmp_path):
    target = tmp_path / "trace"
    target.mkdir(parents=True, exist_ok=True)
    with pytest.raises(Exception) as exc:
        mod.check_side_dir(str(target / "side"), [target], "sauvegarde")
    assert str(exc.value) == (
        "sauvegarde : "
        f"{target / 'side'} chevauche une cible ({target})"
    )


def test_rejects_bare_repo_layout(tmp_path, monkeypatch):
    bare = tmp_path / "bare"
    bare.mkdir(parents=True, exist_ok=True)
    (bare / "HEAD").write_text("x")
    (bare / "objects").mkdir(parents=True, exist_ok=True)
    (bare / "refs").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: {
        "returncode": 1, "stderr": b"", "stdout": b""
    })
    with pytest.raises(Exception) as exc:
        mod.check_side_dir(str(bare / "side"), [], "sauvegarde")
    assert str(exc.value) == (
        "sauvegarde : "
        f"{bare / 'side'} est a l'interieur d'un depot git — interdit"
    )


# decode_text: 21 of 25 modified versions detected
def test_decode_text_utf16le_bom_decodes_and_reencodes():
    raw = b"\xff\xfe" + "Hello".encode("utf-16-le")
    text, encode, codec = mod.decode_text(raw)
    assert text == "Hello"
    assert encode("Hello") == raw
    assert codec == "utf-16-le"


def test_decode_text_utf16be_bom_decodes_and_reencodes():
    raw = b"\xfe\xff" + "Hello".encode("utf-16-be")
    text, encode, codec = mod.decode_text(raw)
    assert text == "Hello"
    assert encode("Hello") == raw
    assert codec == "utf-16-be"


def test_decode_text_utf16le_bom_rejects_zero_terminator():
    with pytest.raises(mod.Refused) as exc_info:
        mod.decode_text(b"\xff\xfe\x00\x00")
    assert str(exc_info.value) == "binaire (octet NUL)"


def test_decode_text_utf8_bom_invalid_bytes_raises_refused():
    with pytest.raises(mod.Refused) as exc_info:
        mod.decode_text(mod.UTF8_BOM + b"\xff")
    assert str(exc_info.value) == "texte illisible (BOM utf-8, octets invalides)"


def test_decode_text_utf8_control_ratio_above_boundary_raises_refused():
    raw = b"a" * 20 + b"\x01\x01"
    with pytest.raises(mod.Refused) as exc_info:
        mod.decode_text(raw)
    assert str(exc_info.value) == "binaire (caracteres de controle)"


def test_decode_text_cp1252_fallback_is_used_for_unencodable_utf8_bytes():
    text, encode, codec = mod.decode_text(b"abc\xc3")
    assert text == "abcÃ"
    assert encode(text) == b"abc\xc3"
    assert codec == "cp1252"


# describe: 4 of 4 modified versions detected
def test_describe_single_occurrence_has_no_space_before_parenthesis():
    assert mod.describe({"occurrences": {"x": 7}}) == " (x=7)"


def test_describe_sorts_by_key_not_by_count():
    assert mod.describe({"occurrences": {"z": 100, "a": 1}}) == " (a=1, z=100)"


# plan_file: 30 of 40 modified versions detected
@pytest.fixture
def trace_file(tmp_path, monkeypatch):
    path = tmp_path / "trace.json"
    path.write_bytes(b'{"token": "secret", "note": "plain"}')
    monkeypatch.setattr(mod, "is_symlink_or_junction", lambda path: False)
    monkeypatch.setattr(mod, "inside_git_dir", lambda path: False)
    monkeypatch.setattr(mod, "inside_bare_repo", lambda path: False)
    monkeypatch.setattr(mod, "is_live_key_file", lambda path: False)
    return path


def tracker(reason=None):
    class Tracker:
        def reason_if_tracked(self, path):
            return reason

    return Tracker()


def base_args_2(path, ordered=None, tracker=tracker(), max_bytes=10000, keyring_paths=None):
    return dict(
        kind="json",
        skip=None,
        ordered=ordered or [("token", "secret")],
        tracker=tracker,
        max_bytes=max_bytes,
        keyring_paths=keyring_paths or [],
    )


def test_plan_file_would_redact_builds_plan(trace_file):
    entry, plan = mod.plan_file(
        trace_file,
        "json",
        skip=None,
        ordered=[("token", "secret")],
        tracker=tracker(),
        max_bytes=10000,
        keyring_paths=[],
    )
    assert entry["status"] == "would-redact"
    assert entry["occurrences"] == {"token": 1}
    assert entry["occurrences_total"] == 1
    assert entry["encoding"] == "utf-8"
    assert entry["bytes_before"] == 36
    assert entry["sha256_before"] == hashlib.sha256(
        b'{"token": "secret", "note": "plain"}'
    ).hexdigest()
    assert plan is not None
    assert plan["new_text"] == '{"token": "[REDACTED:token]", "note": "plain"}'
    assert plan["mode"] == stat.S_IMODE(trace_file.stat().st_mode)
    assert plan["expected"] == (
        36,
        trace_file.stat().st_mtime_ns,
        hashlib.sha256(b'{"token": "secret", "note": "plain"}').hexdigest(),
    )


@needs_symlinks
def test_plan_file_symlink_is_refused(tmp_path, monkeypatch):
    target = tmp_path / "target.json"
    target.write_bytes(b'{"token": "secret"}')
    link = tmp_path / "link.json"
    link.symlink_to(target)
    monkeypatch.setattr(mod, "inside_git_dir", lambda path: False)
    monkeypatch.setattr(mod, "inside_bare_repo", lambda path: False)
    monkeypatch.setattr(mod, "is_live_key_file", lambda path: False)
    entry, plan = mod.plan_file(
        link,
        "json",
        skip=None,
        ordered=[("token", "secret")],
        tracker=tracker(),
        max_bytes=10000,
        keyring_paths=[],
    )
    assert plan is None
    assert entry["status"] == "refused"
    assert entry["reason"] == "lien symbolique ou jonction — ecrire ciblerait la cible"
    assert entry["bytes_before"] is None


def test_plan_file_clean_file_returns_no_plan(trace_file):
    entry, plan = mod.plan_file(
        trace_file,
        "json",
        skip=None,
        ordered=[("token", "nothing"), ("other", "nothing")],
        tracker=tracker(),
        max_bytes=10000,
        keyring_paths=[],
    )
    assert plan is None
    assert entry["status"] == "clean"
    assert entry["encoding"] == "utf-8"
    assert entry["bytes_before"] == 36
    assert entry["occurrences"] == {}
    assert entry["occurrences_total"] == 0
    assert entry["sha256_before"] == hashlib.sha256(trace_file.read_bytes()).hexdigest()
    assert entry["fingerprint_shortened"] is False
    assert entry["restored_ok"] is None
    assert entry["backup"] is None


def test_plan_file_skip_refuses_before_stat(trace_file):
    entry, plan = mod.plan_file(
        trace_file,
        "json",
        skip="ignored",
        ordered=[("token", "secret")],
        tracker=tracker("git tracked"),
        max_bytes=1,
        keyring_paths=[trace_file],
    )
    assert plan is None
    assert entry["status"] == "refused"
    assert entry["reason"] == "ignored"
    assert entry["bytes_before"] is None
    assert entry["sha256_before"] is None


def test_plan_file_non_regular_is_refused_without_stat_changes(tmp_path, monkeypatch):
    directory = tmp_path / "tree"
    directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mod, "is_symlink_or_junction", lambda path: False)
    monkeypatch.setattr(mod, "inside_git_dir", lambda path: False)
    monkeypatch.setattr(mod, "inside_bare_repo", lambda path: False)
    monkeypatch.setattr(mod, "is_live_key_file", lambda path: False)
    entry, plan = mod.plan_file(directory, **base_args_2(directory))
    assert plan is None
    assert entry["status"] == "refused"
    assert entry["reason"] == "pas un fichier regulier"
    assert entry["bytes_before"] is None


# resolve_targets: 4 of 4 modified versions detected
def test_resolve_targets_returns_absolute_existing_paths_and_missing_strings(tmp_path):
    existing = tmp_path / "file.txt"
    existing.write_text("data")
    missing = tmp_path / "missing.txt"
    targets, missing_list = mod.resolve_targets([str(existing), str(missing)])

    assert targets == [existing]
    assert missing_list == [str(missing)]


def test_resolve_targets_handles_multiple_paths_and_preserves_order(tmp_path):
    first = tmp_path / "first"
    first.mkdir(parents=True, exist_ok=True)
    second = tmp_path / "second"
    second.write_text("ok")
    third = tmp_path / "third"
    third.mkdir(parents=True, exist_ok=True)
    fourth = tmp_path / "fourth"

    targets, missing_list = mod.resolve_targets(
        [str(third), str(fourth), str(second), str(first)]
    )

    assert targets == [third, second, first]
    assert missing_list == [str(fourth)]


# root_of: 5 of 5 modified versions detected
def test_root_of_returns_original_when_ancestor_of_target(tmp_path):
    target = tmp_path / "a" / "b"
    path = tmp_path
    assert mod.root_of(path, [target]) == pathlib.Path(path)


def test_root_of_returns_first_matching_target_when_overlapping(tmp_path):
    target_narrow = tmp_path / "a" / "b"
    target_broad = tmp_path / "a"
    path = tmp_path / "a" / "b" / "c"
    assert mod.root_of(path, [target_narrow, target_broad]) == target_narrow
