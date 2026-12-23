"""Unit tests of `scripts/security/redact-local-traces.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 82deade143 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import pytest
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


# _control_ratio: 12 of 15 modified versions detected
def test_control_ratio_no_control_characters():
    assert mod._control_ratio("normal text") == 0.0


def test_control_ratio_counts_c0_del_and_c1_but_not_escape():
    assert mod._control_ratio("\x00") == 1.0
    assert mod._control_ratio("\x7f") == 1.0
    assert mod._control_ratio("\x9f") == 1.0
    assert mod._control_ratio("\x00\x1b") == 0.5


def test_control_ratio_of_an_empty_text_is_zero():
    assert mod._control_ratio("") == 0.0


# _is_live_key_name: 22 of 22 modified versions detected
@pytest.fixture
def path_only(tmp_path):
    return tmp_path


def test_matches_prefix_and_env_suffix_variants():
    assert mod._is_live_key_name("dir", ".env.local") is True
    assert mod._is_live_key_name("dir", ".env.production") is True
    assert mod._is_live_key_name("dir", "my.env") is True
    assert mod._is_live_key_name("dir", ".env") is True


def test_appsettings_json_matches_with_dot_json_suffix(path_only):
    assert mod._is_live_key_name(path_only, "appsettings.json") is True
    assert mod._is_live_key_name(path_only, "appsettings.local.json") is True
    assert mod._is_live_key_name(path_only, "appsettings.settings.json") is True
    assert mod._is_live_key_name(path_only, "myappsettings.json") is False
    assert mod._is_live_key_name(path_only, "appsettings.json.txt") is False


def test_exact_names_and_nested_parent_detection(path_only):
    assert mod._is_live_key_name(path_only / "credentials.json", "credentials.json") is True
    assert mod._is_live_key_name(path_only / ".netrc", ".netrc") is True
    assert mod._is_live_key_name(path_only / "secrets.json", "secrets.json") is True
    assert mod._is_live_key_name(path_only / "mcp_settings.json", "mcp_settings.json") is True

    deep_ssh = path_only / "a" / "b" / ".ssh" / "id_rsa"
    assert mod._is_live_key_name(deep_ssh, "id_rsa") is True
    assert mod._is_live_key_name(path_only / "a" / "b" / "config.json", "config.json") is False
    assert mod._is_live_key_name(path_only / "a" / "b" / ".docker" / "config.json",
                                 "config.json") is True


# _unquote: 12 of 13 modified versions detected
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ('"hello world"', "hello world"),
        ("'single quotes'", "single quotes"),
        ('""', ""),
        ("''", ""),
        ("unquoted", "unquoted"),
        ("'unquoted", "'unquoted"),
        ("unquoted'", "unquoted'"),
    ],
)
def test_unquote_strips_matching_single_or_double_quotes(value, expected):
    assert mod._unquote(value) == expected


def test_unquote_keeps_a_lone_quote():
    assert mod._unquote("'") == "'"
    assert mod._unquote('"') == '"'


# inside_bare_repo: 10 of 10 modified versions detected
def _make_layout(root: Path, *, head: bool, objects: bool, refs: bool) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if head:
        (root / "HEAD").touch()
    if objects:
        (root / "objects").mkdir(parents=True, exist_ok=True)
    if refs:
        (root / "refs").mkdir(parents=True, exist_ok=True)
    return root


def test_inside_bare_repo_false_for_bare_cache_layout(tmp_path: Path) -> None:
    bare_cache = tmp_path / ".mathlib-cache"
    _make_layout(bare_cache, head=False, objects=True, refs=True)
    assert mod.inside_bare_repo(bare_cache / "foo") is False


def test_inside_bare_repo_cache_layout_does_not_block_outer_repo(tmp_path: Path) -> None:
    repo = _make_layout(tmp_path / "repo", head=True, objects=True, refs=True)
    bare_cache = tmp_path / ".mathlib-cache"
    _make_layout(bare_cache, head=False, objects=True, refs=True)
    assert mod.inside_bare_repo(bare_cache / "foo") is False
    assert mod.inside_bare_repo(repo / "foo") is True


# is_symlink_or_junction: 7 of 9 modified versions detected
@needs_symlinks
def test_returns_true_for_a_directory_symlink(tmp_path):
    target = tmp_path / "target"
    target.mkdir(parents=True, exist_ok=True)
    link = tmp_path / "link_to_dir"
    link.symlink_to(target)
    assert mod.is_symlink_or_junction(str(link)) is True


def test_returns_false_for_a_regular_directory(tmp_path):
    directory = tmp_path / "regular_dir"
    directory.mkdir(parents=True, exist_ok=True)
    assert mod.is_symlink_or_junction(str(directory)) is False


def test_returns_false_for_a_missing_path(tmp_path):
    missing = tmp_path / "does_not_exist"
    assert mod.is_symlink_or_junction(str(missing)) is False


# read_keyring_text: 10 of 10 modified versions detected
@pytest.fixture
def keyring(tmp_path):
    return tmp_path / "keys"


def test_read_utf8_drops_the_bom(keyring):
    keyring.write_bytes(b"\xef\xbb\xbfuser:pass\n")
    assert mod.read_keyring_text(keyring) == "user:pass\n"


def test_read_utf16_be_drops_the_bom(keyring):
    keyring.write_bytes(
        b"\xfe\xff" + "user:pass\n".encode("utf-16-be")
    )
    assert mod.read_keyring_text(keyring) == "user:pass\n"


def test_read_invalid_bytes_falls_back_to_latin_1(keyring):
    keyring.write_bytes(b"\x80\x81\x82")
    assert mod.read_keyring_text(keyring) == "\x80\x81\x82"


# split_names: 4 of 4 modified versions detected
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("A", ["A"]),
        ("A, B", ["A", "B"]),
        ("  A,  B  ", ["A", "B"]),
        ("A,,B", None),
        ("A, ,B", None),
        ("A,B,", None),
        (",A", None),
        ("", None),
        ("   ", None),
        (",", None),
    ],
)
def test_split_names_valid_and_invalid(raw, expected):
    if expected is None:
        with pytest.raises(mod.ConfigError):
            mod.split_names(raw)
    else:
        assert mod.split_names(raw) == expected


def test_split_names_refuses_a_name_with_a_space():
    with pytest.raises(mod.ConfigError):
        mod.split_names("A, B C")
