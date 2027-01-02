"""Unit tests of `scripts/diagnostic/check-degraded-escalations.py`, written by a local model, kept by execution.

A test is here because it passes on the code of commit 82deade143 and fails on at
least one modified version of the function it covers. The figure next to each
function is the share of its modified versions that these tests detect.
A failure means the behaviour changed: if that is what you wanted, update or
delete the test. Generator: jsboige/jsboige-mcp-servers, servers/sk-agent/harness/unit_tests.
"""

import importlib.util
import json
import pytest
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SOURCE = (Path(__file__).resolve().parent / "../../diagnostic/check-degraded-escalations.py").resolve()


def _load():
    if str(SOURCE.parent) not in sys.path:
        sys.path.insert(0, str(SOURCE.parent))
    spec = importlib.util.spec_from_file_location("gen_check_degraded_escalations", SOURCE)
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


# _author_lane: 9 of 9 modified versions detected
def test_author_lane_dict_with_machine_and_workspace():
    lane, machine = mod._author_lane({"machineId": "machine-1", "workspace": "ws"})
    assert lane == "machine-1:ws"
    assert machine == "machine-1"


def test_author_lane_none_returns_empty_values():
    lane, machine = mod._author_lane(None)
    assert lane == ""
    assert machine == ""


# _format_lock_holder: 14 of 14 modified versions detected
@pytest.fixture
def holder():
    return {
        "pid": 1234,
        "seat": 7,
        "started_at": "2025-01-01T00:00:00",
        "ring": True,
        "interpreter": "CPython",
    }


def test_format_lock_holder_no_holder_without_age():
    assert mod._format_lock_holder(None, None) == "verrou illisible"


def test_format_lock_holder_rounds_the_age_and_says_whether_it_rings(holder):
    assert mod._format_lock_holder(holder, None) == (
        "pid 1234 siege 7 depuis 2025-01-01T00:00:00 "
        "(age ?), --ring, CPython"
    )
    assert mod._format_lock_holder(holder, 12.49) == (
        "pid 1234 siege 7 depuis 2025-01-01T00:00:00 "
        "(age 12 s), --ring, CPython"
    )
    holder_no_ring = dict(holder)
    holder_no_ring["ring"] = False
    assert mod._format_lock_holder(holder_no_ring, 1) == (
        "pid 1234 siege 7 depuis 2025-01-01T00:00:00 "
        "(age 1 s), sans --ring, CPython"
    )


# _holder_is_dead: 9 of 10 modified versions detected
def test_holder_of_this_seat_with_a_dead_pid_is_dead(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "workstation")
    holder = {"pid": 2, "seat": "workstation"}
    with mock.patch.object(mod, "_pid_alive", return_value=False):
        assert mod._holder_is_dead(holder) is True


def test_holder_of_another_seat_is_not_dead_and_its_pid_is_not_probed(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "local-seat")
    calls = []
    monkeypatch.setattr(mod, "_pid_alive", lambda pid: calls.append(pid) or False)
    holder = {"pid": 2, "seat": "remote-seat"}
    assert mod._holder_is_dead(holder) is False
    assert calls == []


# _lock_age_s: 6 of 6 modified versions detected
def test_lock_age_s_uses_holder_started_epoch_when_integer():
    assert mod._lock_age_s(
        "unused", {"started_epoch": 100}, 150
    ) == 50.0


def test_lock_age_s_falls_back_to_stat_when_holder_missing_key(tmp_path):
    path = tmp_path / "lock"
    path.write_text("x")
    stamp = path.stat().st_mtime
    assert mod._lock_age_s(path, {"started_epoch": None}, stamp + 5.0) == 5.0


# archive_husk_pg_gap_error: 5 of 5 modified versions detected
def test_archive_husk_pg_gap_error_on_the_first_pass_without_retry_note():
    key, name, detail = "LOT1", "FEN", "nothing here"
    expected = (
        "LOT1/FEN: coque NON ETABLIE — 'frontmatter manquant' ET fenetre "
        "PG partielle sur cette lecture (nothing here) : PG n'a pas repondu, "
        "le lot peut exister hors du fichier local ; relance bornee : sans "
        "succes ; un [REPAIRED] ou une escalade archivee serait invisible ; "
        "mesure partielle"
    )
    assert mod.archive_husk_pg_gap_error(key, name, detail) == expected


def test_archive_husk_pg_gap_error_with_retry_note_and_second_pass():
    key, name, detail = "LOT2", "FEN2", "fichier list [10 lots PG]"
    expected = (
        "LOT2/FEN2: coque NON ETABLIE (seconde passe) — 'frontmatter "
        "manquant' ET fenetre PG partielle sur cette lecture "
        "(fichier list [10 lots PG]) : PG n'a pas repondu, le lot peut exister "
        "hors du fichier local ; relance bornee : 3 tentatives echouees ; un "
        "[REPAIRED] ou une escalade archivee serait invisible ; mesure partielle"
    )
    assert (
        mod.archive_husk_pg_gap_error(
            key, name, detail, retry_note="3 tentatives echouees",
            second_pass=True,
        ) == expected
    )


# archive_husk_pg_gap_is_transient: 4 of 4 modified versions detected
@pytest.mark.parametrize(
    "detail",
    [
        "",
        "frontmatter manquant",
        "FENÊTRE PARTIELLE",
        "frontmatter present",
        "frontmatter manquant: FENÊTRE LOCALE",
    ],
)
def test_archive_husk_pg_gap_is_transient_returns_false_without_both_signatures(detail):
    assert mod.archive_husk_pg_gap_is_transient(detail) is False


def test_archive_husk_pg_gap_is_transient_is_case_insensitive():
    assert mod.archive_husk_pg_gap_is_transient(
        "Frontmatter Manquant - Fenetre Partielle"
    ) is True


# archive_listing_pg_window: 7 of 7 modified versions detected
def test_archive_listing_pg_window_accepts_window_at_lstriped_head():
    text = "   \n\t\t{ \"pgArchiveWindow\" : \"1000\" }"
    result = {"content": [{"type": "text", "text": text}]}
    assert mod.archive_listing_pg_window(result) == "1000"


@pytest.mark.parametrize(
    "payload",
    [
        "null",
        "[]",
        '"5000"',
        '{"other": "5000"}',
        '{"pgArchiveWindow": null}',
        '{"pgArchiveWindow": 5000}',
        '{"pgArchiveWindow": ""}',
        '{"pgArchiveWindow": []}',
        '{"pgArchiveWindow": {"a": "b"}}',
        '{not-json}',
        "pgArchiveWindow: 5000",
    ],
)
def test_archive_listing_pg_window_returns_none_for_payload_without_valid_window(payload):
    result = {"content": [{"type": "text", "text": payload}]}
    assert mod.archive_listing_pg_window(result) is None


# archive_names_from_listing: 10 of 10 modified versions detected
@pytest.fixture
def ok_payload():
    return {"success": True, "archives": ["a.txt", "b.txt"]}


def test_archive_names_of_a_failed_listing_are_none(ok_payload):
    ok_payload["success"] = False
    ok_payload["archives"] = ["a.txt"]
    result = {"content": [{"type": "text", "text": "1"}]}
    result["content"][0]["text"] = json.dumps(ok_payload)

    assert mod.archive_names_from_listing(result) is None


def test_archive_names_drop_non_strings_and_empty_strings(ok_payload):
    ok_payload["archives"] = ["keep.txt", 42, None, "", "also.txt"]
    result = {"content": [{"type": "text", "text": "1"}]}
    result["content"][0]["text"] = json.dumps(ok_payload)

    assert mod.archive_names_from_listing(result) == ["keep.txt", "also.txt"]


# archive_window_husk_error: 5 of 5 modified versions detected
def test_archive_window_husk_error_fallback_name_is_dated():
    key = "k"
    name = "workspace-roo-extensions-2026-11-10T21-00-47-fallback.md"
    detail = "DASH-1000 [fichier list]"

    expected = (
        f"{key}/{name}: archive de la fenetre rejetee (frontmatter "
        f"manquant) ({mod.archive_detail_excerpt(detail)}) — coque vide OU "
        f"archive fraiche mal hydratee (placeholder DriveFS, #4796) : un "
        f"[REPAIRED] ou une escalade archivee serait invisible ; mesure "
        f"partielle"
    )

    assert mod.archive_window_husk_error(key, name, detail) == expected


def test_archive_window_husk_error_empty_detail_and_no_note():
    key = "k"
    name = "workspace-roo-extensions.md"
    detail = ""

    expected = (
        f"{key}/{name}: archive non datable (nom sans horodatage, "
        f"conservee faute de preuve d'anciennete, #4804) rejetee (frontmatter "
        f"manquant) () — coque vide OU archive fraiche mal hydratee "
        f"(placeholder DriveFS, #4796) : un [REPAIRED] ou une escalade "
        f"archivee serait invisible ; mesure partielle"
    )

    assert mod.archive_window_husk_error(key, name, detail) == expected


# archive_window_pg_gap_error: 5 of 5 modified versions detected
def test_archive_window_pg_gap_error_marks_the_second_pass():
    detail = "dossier 2024-01-01 10:00:00 [FENETRE PARTIELLE sur 12 lots PG]"
    result = mod.archive_window_pg_gap_error(
        "KEY", "name", detail, retry_note="relance", second_pass=True
    )
    assert result == (
        "KEY/name: archive NON LUE (seconde passe) — 'introuvable' sur le "
        "miroir du serveur qui a repondu ET fenetre PG partielle sur cette "
        "lecture (dossier 2024-01-01 10:00:00 [FENETRE PARTIELLE sur 12 "
        "lots PG]) : PG n'a pas repondu a temps ou a echoue, le lot peut "
        "exister hors de portee du miroir ; relance bornee : relance ; un "
        "[REPAIRED] ou une escalade archivee serait invisible ; mesure partielle"
    )


def test_archive_window_pg_gap_error_with_empty_detail_and_retry_note():
    result = mod.archive_window_pg_gap_error(
        "KEY", "name", "", retry_note=""
    )
    assert result == (
        "KEY/name: archive NON LUE — 'introuvable' sur le miroir du serveur "
        "qui a repondu ET fenetre PG partielle sur cette lecture () : PG n'a "
        "pas repondu a temps ou a echoue, le lot peut exister hors de portee "
        "du miroir ; relance bornee : sans succes ; un [REPAIRED] ou une "
        "escalade archivee serait invisible ; mesure partielle"
    )


# census_arguments: 11 of 12 modified versions detected
def test_census_arguments_of_a_machine_keep_the_tags_as_given():
    arguments = mod.census_arguments(
        tags=("degraded", "repaired", "repaired"),
        key="machine-po-2024",
        since="2024-11-11T10:00:00Z",
    )

    assert arguments == {
        "action": "census",
        "tags": ["degraded", "repaired", "repaired"],
        "maxChars": 0,
        "type": "machine",
        "machineId": "po-2024",
        "since": "2024-11-11T10:00:00Z",
    }


def test_census_arguments_of_a_workspace():
    arguments = mod.census_arguments(
        tags=("degraded", "repaired"),
        key="workspace-roo",
        since="2024-11-11T10:00:00Z",
    )
    assert arguments == {
        "action": "census",
        "tags": ["degraded", "repaired"],
        "maxChars": 0,
        "type": "workspace",
        "workspace": "roo",
        "since": "2024-11-11T10:00:00Z",
    }


# census_messages_from_json: 17 of 18 modified versions detected
@pytest.mark.parametrize("payload", [
    {"success": False, "pgCensusWindow": "fenetre 1", "message": "autre", "messages": []},
    {"success": False, "message": "autre", "messages": []},
    {"success": False, "messages": []},
    {"success": None, "pgCensusWindow": "fenetre 1", "messages": []},
    {"success": 1, "pgCensusWindow": "fenetre 1", "messages": []},
])
def test_failed_census_returns_messages_none_and_reason(payload):
    text = json.dumps(payload)
    messages, reason = mod.census_messages_from_json(text)
    assert messages is None
    if payload.get("pgCensusWindow") == "fenetre 1":
        assert reason == "fenetre 1"
    elif payload.get("message") == "autre":
        assert reason == "autre"
    else:
        assert reason == "sans motif"


def test_leading_tokens_may_come_after_messages():
    payload = {"messages": ["b"], "leadingTokens": True, "success": True}
    messages, reason = mod.census_messages_from_json(json.dumps(payload))
    assert messages == ["b"]
    assert reason is None


def test_census_that_is_not_json_raises_value_error():
    with pytest.raises(ValueError) as excinfo:
        mod.census_messages_from_json(None)
    assert str(excinfo.value) == "reponse census non-JSON (pas de repli)"


def test_messages_not_a_list_raises_value_error():
    payload = {
        "success": True,
        "messages": "pas une liste",
        "leadingTokens": True,
    }
    with pytest.raises(ValueError) as excinfo:
        mod.census_messages_from_json(json.dumps(payload))
    assert str(excinfo.value) == "enveloppe census sans messages[]"


def test_census_incomplete_reason_mentions_untagged_repair():
    payload = {
        "success": True,
        "messages": [{"id": "m1"}],
        "leadingTokens": False,
    }
    with pytest.raises(mod.CensusIncomplete) as excinfo:
        mod.census_messages_from_json(json.dumps(payload))
    assert str(excinfo.value) == (
        "le serveur ne lit que la colonne tags, pas le jeton de tete du "
        "corps : une reparation non taguee resterait invisible et sa "
        "declaration sonnerait a tort"
    )


# census_page_rows: 15 of 20 modified versions detected
def test_census_page_rows_of_a_non_string_is_none():
    assert mod.census_page_rows(None) is None
    assert mod.census_page_rows(123) is None


def test_census_page_rows_stops_at_the_first_row_it_cannot_decode():
    text = (
        '{"success":true,"messages":['
        '{"id":1},not-json]'
    )
    assert mod.census_page_rows(text) == [{"id": 1}]


def test_census_page_rows_accepts_a_trailing_comma():
    text = (
        '{"success":true,"messages":['
        '{"id":1,"tokens":10},'
        '{"id":2,"tokens":20},'
        ']'
    )
    assert mod.census_page_rows(text) == [
        {"id": 1, "tokens": 10},
        {"id": 2, "tokens": 20},
    ]


# classify_known_host_defect: 11 of 11 modified versions detected
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("#3345", "#3345"),
        ("Bug #3345", "#3345"),
        ("3345", None),
        ("#33450", None),
        ("#334", None),
        ("33450", None),
    ],
)
def test_classify_known_host_defect_issue_ref(text, expected):
    assert mod.classify_known_host_defect(text) == expected


def test_classify_known_host_defect_reads_past_160_characters():
    assert mod.classify_known_host_defect("x" * 160 + " worktree refuse isolation") == "#3345"


# declaration_text: 9 of 9 modified versions detected
def test_declaration_text_stops_at_unrelated_non_empty_line():
    body = "[msg: id]\n[DEGRADED] mcp muet\n[other: x]"
    assert mod.declaration_text(body) == "[DEGRADED] mcp muet\n[other: x]"


def test_declaration_text_handles_body_of_only_empty_lines():
    body = "\n\n  \n"
    assert mod.declaration_text(body) == ""


def test_declaration_text_preserves_body_when_no_metadata_line():
    body = "[DEGRADED] mcp muet"
    assert mod.declaration_text(body) == "[DEGRADED] mcp muet"


def test_declaration_text_handles_metadata_line_containing_colon_inside_brackets():
    body = "[msg: id: with: colon]\n[tags: a]\n[DEGRADED] mcp muet"
    assert mod.declaration_text(body) == "[DEGRADED] mcp muet"


# is_declaration: 8 of 10 modified versions detected
def test_is_declaration_does_not_count_ringing_tag_as_declaration():
    entry = {"tags": ["degraded-escalation"]}
    assert mod.is_declaration(entry, "degraded-escalation", None) is False


def test_is_declaration_counts_token_name_present_in_tags():
    entry = {"tags": ["mcp", "muet"]}
    assert mod.is_declaration(entry, "mcp", None) is True


# read_arguments_for_key: 27 of 27 modified versions detected
@pytest.mark.parametrize(
    "key, expected",
    [
        ("global",
         {"action": "read", "section": "intercom",
          "intercomLimit": 2, "format": "json", "type": "global"}),
        ("machine-po-2024",
         {"action": "read", "section": "intercom",
          "intercomLimit": 2, "format": "json", "type": "machine",
          "machineId": "po-2024"}),
        ("workspace-myia-ai-01",
         {"action": "read", "section": "intercom",
          "intercomLimit": 2, "format": "json", "type": "workspace",
          "workspace": "myia-ai-01"}),
        ("nu",
         {"action": "read", "section": "intercom",
          "intercomLimit": 2, "format": "json", "type": "workspace",
          "workspace": "nu"}),
        ("",
         {"action": "read", "section": "intercom",
          "intercomLimit": 2, "format": "json", "type": "workspace",
          "workspace": ""}),
    ],
)
def test_read_arguments_for_key_branches(key, expected):
    assert mod.read_arguments_for_key(key, 2) == expected


def test_read_arguments_for_key_pass_the_intercom_limit():
    arguments = mod.read_arguments_for_key("machine-po-2024", 10)
    assert arguments["intercomLimit"] == 10


# repair_names: 14 of 17 modified versions detected
def make_repair(body):
    return {"body": body}


def make_escalation(id="ESC-12345678", body=""):
    return {"id": id, "ts": datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone.utc), "body": body}


def test_repair_names_matches_issue_reference_from_body():
    repair = make_repair("portée: #4741")
    escalation = make_escalation(body="La reference #4741 a été corrigée.")
    assert mod.repair_names(repair, {"#4741"}, set(), escalation) is True


def test_repair_names_ignores_body_reference_without_scope_marker():
    repair = make_repair("l'issue #4741 a été réparée")
    escalation = make_escalation(body="corps mentionnant l'issue #4741")
    assert mod.repair_names(repair, set(), set(), escalation) is False


def test_repair_names_matches_message_id_at_minimum_length():
    repair = make_repair("portée: ESC-1234567")
    escalation = make_escalation(id="ESC-1234567")
    assert mod.repair_names(repair, set(), set(), escalation) is True


# repair_scope: 8 of 8 modified versions detected
@pytest.fixture
def repair_body():
    """Corps sans ligne de marqueur : pas de scope."""
    return (
        "Correction : repaired. "
        "Portée : #4741, à 08:00Z."
    )


def test_repair_scope_without_marker_is_unscoped(repair_body):
    repair = {"body": repair_body}
    assert mod.repair_scope(repair) == (set(), set(), False)


def test_repair_scope_reads_issue_refs_and_times():
    body = "scope: #4741, 08:00Z\nportée: 19:59Z"
    repair = {"body": body}
    refs, times, scoped = mod.repair_scope(repair)
    assert scoped is True
    assert refs == {"#4741"}
    assert times == {("08", "00"), ("19", "59")}


# ring_apart_counts: 8 of 8 modified versions detected
def test_ring_apart_counts_of_nothing_is_empty():
    assert mod.ring_apart_counts([]) == ""


def test_ring_apart_counts_an_empty_defect_as_without_reference():
    assert mod.ring_apart_counts([{"known_defect": ""}, {"known_defect": "REF"}]) == "REF x1, sans reference x1"


# ring_apart_headline: 7 of 7 modified versions detected
def test_ring_apart_headline_reader_without_remediation_omits_remediation():
    host = [{"known_defect": "bug-1"}]
    headline = mod.ring_apart_headline(host, [])
    assert headline == (
        "[ASK-USER][DEGRADED-ESCALATION] aucune panne reparable en retard ; "
        "1 escalade(s) rangee(s) a part (1 defaut connu de l'hote : "
        "bug-1 x1, 0 panne du lecteur)."
    )


def test_ring_apart_headline_nonzero_remediation_count():
    # The original counts the reader entries as "panne du lecteur".
    host = [{"known_defect": "bug-1"}]
    reader = [{"remediation": "fix"}, {"remediation": "fix"}]
    headline = mod.ring_apart_headline(host, reader)
    assert "3 escalade(s) rangee(s) a part" in headline
    assert "2 panne du lecteur" in headline
    assert "remede siege du lecteur : variable ORGAN_ENV_FILE (chemin) " \
           "ou --env-file." in headline


# ring_lane_groups: 16 of 16 modified versions detected
def test_ring_lane_groups_count_escalations_per_lane():
    items = [
        {"lane": "lane", "posted": 10, "id": "a"},
        {"lane": "lane", "posted": 5, "id": "b"},
        {"lane": "lane", "posted": 8, "id": "c"},
        {"lane": "lane", "posted": 3, "id": "d"},
        {"lane": "other", "posted": 1, "id": "e"},
    ]
    assert mod.ring_lane_groups(items) == [
        ("other", 1, {"lane": "other", "posted": 1, "id": "e"}),
        ("lane", 4, {"lane": "lane", "posted": 3, "id": "d"}),
    ]


def test_ring_lane_groups_keep_the_first_of_equal_dates():
    items = [
        {"lane": "A", "posted": "2025-01-01T00:00:00", "id": "a1"},
        {"lane": "A", "posted": "2025-01-01T00:00:00", "id": "a2"},
        {"lane": "A", "posted": "2025-01-01T00:00:00", "id": "a3"},
    ]
    groups = mod.ring_lane_groups(items)

    assert groups == [("A", 3, items[0])]


def test_ring_lane_groups_break_a_tie_by_lane_name():
    items = [
        {"lane": "B", "posted": "2025-01-01T00:00:00", "id": "b1"},
        {"lane": "A", "posted": "2025-01-01T00:00:00", "id": "a1"},
    ]
    groups = mod.ring_lane_groups(items)

    assert [lane for lane, _, _ in groups] == ["A", "B"]


# usable_bound: 7 of 8 modified versions detected
def test_usable_bound_writes_warning_to_stderr_not_stdout(capsys):
    assert mod.usable_bound("0", 4, "--ring-timeout") == 4.0
    captured = capsys.readouterr()
    assert captured.err == (
        "WARNING: --ring-timeout '0' n'est pas une borne exploitable "
        "(finie et > 0) — defaut 4 s applique\n"
    )
    assert captured.out == ""


def test_usable_bound_boundary_just_above_zero_is_usable():
    assert mod.usable_bound("0.000001", 1, "--ring-timeout") == 0.000001
