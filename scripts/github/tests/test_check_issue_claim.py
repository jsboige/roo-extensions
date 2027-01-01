#!/usr/bin/env python3
"""test_check_issue_claim.py — tests unitaires pour #3676 (ADR 017) + #4114.

Couverture :
  - parse_iso_utc : stamps serveur Z et +00:00
  - extract_lane : identité lane machine[:workspace] (#4114), token machine
    seul, absent, casse, workspace case-preserved
  - scan_comment_events : line-anchored (prose = non-événement, #10228),
    tolérance décoration (**, ##, liste), multi-marqueurs multi-lignes,
    insensible à la casse
  - reduce_claims : dernier marqueur gagne, tri par createdAt serveur
    (pas l'ordre d'entrée), close sans open = no-op, sentinel unowned,
    release legacy ne ferme pas un verrou lane (#4114 fail-closed)
  - classify : blocage autre lane, STALE au-delà du seuil, propre claim
    = reprise, claim sans propriétaire = fail-closed, sémantique
    machine:workspace (#4114) : même machine+même workspace = self, même
    machine+workspace différent = foreign, legacy sans workspace = foreign
    + LEGACY_CLAIM (fail-closed)
  - default_agent / detect_workspace : composition lane, walk-up toplevel,
    dégradation machine seule hors dépôt
  - main : end-to-end bloqué / clear / reprise, issue fermée, composition
    --workspace depuis COMPUTERNAME
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

# Permet l'import depuis le repertoire parent
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from check_issue_claim import (
    DEFAULT_REPO,
    SUBMODULE_REPO,
    classify,
    classify_number,
    classify_volet,
    default_agent,
    detect_workspace,
    extract_lane,
    extract_volet,
    fetch_issue,
    main,
    parse_iso_utc,
    post_comment,
    scan_scoped_events,
    reduce_claims,
    reduce_scoped_claims,
    resolve_repo,
    scan_comment_events,
)

T0 = datetime(2026, 9, 15, 12, 0, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def comment(body, created_at):
    return {"body": body, "createdAt": iso(created_at)}


class TestParseIsoUtc(unittest.TestCase):
    def test_z_suffix(self):
        self.assertEqual(parse_iso_utc("2026-09-15T12:00:00Z"), T0)

    def test_offset(self):
        self.assertEqual(parse_iso_utc("2026-09-15T14:00:00+02:00"), T0)

    def test_naive_defensive(self):
        parsed = parse_iso_utc("2026-09-15T12:00:00")
        self.assertEqual(parsed.tzinfo, timezone.utc)


class TestExtractLane(unittest.TestCase):
    def test_fleet_tokens(self):
        for token in ("myia-ai-01", "myia-po-2026", "myia-web1"):
            self.assertEqual(
                extract_lane(f"[CLAIMED] {token} -- work"), token
            )

    def test_case_insensitive(self):
        self.assertEqual(extract_lane("[CLAIMED] MYIA-PO-2026 -- work"), "myia-po-2026")

    def test_absent(self):
        self.assertIsNone(extract_lane("[CLAIMED] starting work now"))

    def test_machine_workspace_suffix(self):
        # #4114 : l'identité de claim est la lane machine:workspace
        self.assertEqual(
            extract_lane("[CLAIMED] myia-po-2026:roo-extensions -- work"),
            "myia-po-2026:roo-extensions",
        )

    def test_workspace_case_preserved_machine_lowered(self):
        # La casse du workspace est conservée (affichage) ; seule la machine
        # est normalisée -- les COMPARAISONS sont insensibles à la casse.
        self.assertEqual(
            extract_lane("[CLAIMED] MYIA-PO-2026:CoursIA-2 -- work"),
            "myia-po-2026:CoursIA-2",
        )

    def test_accented_workspace_is_read_whole(self):
        # #5383 : `LivresAgités` se lisait `LivresAgit` -- la lane prenait son
        # propre claim pour celui d'une autre.
        lane = "myia-ai-01:LivresAgités"
        self.assertEqual(extract_lane(f"[CLAIMED] {lane} -- work"), lane)
        state = reduce_claims([comment(f"[CLAIMED] {lane} -- work", T0)])
        blocking, _, notes = classify(state, lane, 24.0, now=T0 + timedelta(hours=2))
        self.assertEqual((blocking, len(notes)), ([], 1))

    def test_colon_without_workspace_token_is_machine_only(self):
        # "myia-po-2026: 12:00" (horodatage en prose) : le ':' non suivi d'un
        # token workspace ne fabrique pas une lane fantôme.
        self.assertEqual(
            extract_lane("[CLAIMED] myia-po-2026: pending review"), "myia-po-2026"
        )

    def test_machine_on_other_line_not_attributed(self):
        # la machine citée sur une AUTRE ligne que le marqueur n'est pas
        # attribuée à ce marqueur : le claim devient unowned -> fail-closed
        events = list(
            scan_comment_events("[CLAIMED] commencing\ncontext: myia-po-2025 did X before")
        )
        marker, machine, _line = events[0]
        self.assertEqual(marker, "CLAIMED")
        self.assertIsNone(machine)
        # une machine citée en prose sans marqueur = pas d'événement du tout
        self.assertEqual(
            list(scan_comment_events("cc myia-po-2025 who claimed earlier")), []
        )


class TestScanCommentEvents(unittest.TestCase):
    def test_line_anchored_mid_prose_is_not_event(self):
        body = (
            "[CLAIMED] myia-po-2023 -- start\n"
            "Release with `[RELEASED]` when your PR lands.\n"  # prose (#10228)
        )
        events = [e[0] for e in scan_comment_events(body)]
        self.assertEqual(events, ["CLAIMED"])

    def test_decoration_tolerance(self):
        for decorated in (
            "**[CLAIMED] myia-po-2023 -- x**",
            "## [CLAIMED] myia-po-2023 -- x",
            "- [CLAIMED] myia-po-2023 -- x",
            "[claimed] myia-po-2023 -- x",
            "`[CLAIMED] myia-po-2023 -- x`",  # inline-code decoration (#3826)
        ):
            events = list(scan_comment_events(decorated))
            self.assertEqual(len(events), 1, decorated)
            self.assertEqual(events[0][0], "CLAIMED", decorated)

    def test_multi_marker_across_lines_last_wins(self):
        body = "[CLAIMED] myia-po-2023 -- take\n[DONE] myia-po-2023 -- delivered"
        events = list(scan_comment_events(body))
        self.assertEqual([e[0] for e in events], ["CLAIMED", "DONE"])

    def test_status_comment_citing_multiple_backticked_markers_is_inert(self):
        # #4818 : un commentaire d'état qui ÉNUMÈRE les claims d'autres lanes
        # (puce + marqueur entre backticks, forme du fil #4814) n'est pas une
        # série d'événements. Sur la base, les deux citations rouvrent/rajeunissent.
        body = (
            "État des claims :\n"
            "- `[CLAIMED]` **myia-po-2024:roo-extensions** à 08:31:43Z\n"
            "- `[CLAIMED]` **myia-po-2028:roo-extensions** à 10:14:56Z\n"
        )
        self.assertEqual(list(scan_comment_events(body)), [])

    def test_mixed_comment_keeps_unquoted_events_only(self):
        # Garde-fou du discriminant : dans un commentaire multi-marqueurs, seule
        # la citation backtiquée est ignorée ; un marqueur NU reste un événement
        # (le protocole worker #4000 met RESULT puis CLAIMED nus dans un corps).
        body = (
            "- `[CLAIMED]` **myia-po-2024:roo-extensions** à 08:31:43Z\n"
            "[CLAIMED] myia-po-2026 -- real event on the next line\n"
        )
        events = list(scan_comment_events(body))
        self.assertEqual([e[0] for e in events], ["CLAIMED"])
        self.assertEqual(events[0][1], "myia-po-2026")

    def test_marker_at_line_start_only(self):
        # un marqueur précédé de texte sur la même ligne = prose
        self.assertEqual(
            list(scan_comment_events("fixed per [CLAIMED] myia-po-2023 earlier")), []
        )


class TestReduceClaims(unittest.TestCase):
    def test_last_marker_wins_per_machine(self):
        comments = [
            comment("[CLAIMED] myia-po-2023 -- start", T0),
            comment("[RELEASED] myia-po-2023 -- pivot", T0 + timedelta(hours=1)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2023"]["state"], "released")

    def test_server_created_at_orders_not_input(self):
        # entrées dans le désordre : le claim T0+1h doit être l'état final
        comments = [
            comment("[CLAIMED] myia-po-2024 -- second", T0 + timedelta(hours=1)),
            comment("[CLAIMED] myia-po-2024 -- first", T0),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2024"]["since"], T0 + timedelta(hours=1))

    def test_close_without_open_is_noop(self):
        state = reduce_claims([comment("[DONE] myia-po-2025 -- report", T0)])
        self.assertNotIn("myia-po-2025", state)

    def test_unowned_claim_is_sentinel(self):
        state = reduce_claims([comment("[CLAIMED] starting now", T0)])
        self.assertIn(None, state)
        self.assertEqual(state[None]["state"], "active")

    def test_unowned_release_closes_unowned_claim(self):
        comments = [
            comment("[CLAIMED] starting now", T0),
            comment("[RELEASED] done here", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state[None]["state"], "released")

    def test_wellformed_claim_alone_leaves_unowned_claim_active(self):
        # Mesuré 13/11 : re-poster un [CLAIMED] bien formé ne répare PAS un
        # marqueur sans propriétaire -- il ouvre un second claim, l'entrée
        # sans propriétaire reste active et l'issue reste bloquée.
        comments = [
            comment("[CLAIMED] starting now", T0),
            comment("[CLAIMED] myia-po-2025 -- taking over", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state[None]["state"], "active")
        self.assertEqual(state["myia-po-2025"]["state"], "active")

    def test_named_release_does_not_close_unowned_claim(self):
        # La levée porte l'identité de la pose (#4114, symétrique) : un
        # [RELEASED] qui nomme une machine ferme l'entrée de CETTE lane,
        # jamais l'entrée sans propriétaire.
        comments = [
            comment("[CLAIMED] starting now", T0),
            comment("[RELEASED] myia-ai-01:roo-extensions -- repair", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state[None]["state"], "active")

    def test_off_fleet_lane_token_is_unowned(self):
        # Une lane sans machine de la flotte (session cloud hors flotte) n'a
        # pas de jeton reconnu : son [CLAIMED] tombe dans la sentinelle. Le
        # protocole docs/harness/reference/off-fleet-cloud-sessions.md en
        # dépend (le verrou est posé par la lane qui parraine) : changer ce
        # comportement, c'est mettre ce document à jour.
        state = reduce_claims(
            [comment("[CLAIMED] lane astra:roo-extensions -- triage", T0)]
        )
        self.assertEqual(list(state), [None])
        sponsored = reduce_claims(
            [comment("[CLAIMED] myia-ai-01:roo-extensions -- reserved for off-fleet session astra", T0)]
        )
        self.assertEqual(list(sponsored), ["myia-ai-01:roo-extensions"])

    def test_machines_independent(self):
        comments = [
            comment("[CLAIMED] myia-po-2023 -- a", T0),
            comment("[CLAIMED] myia-web1 -- b", T0 + timedelta(minutes=5)),
            comment("[DONE] myia-po-2023 -- a shipped", T0 + timedelta(hours=3)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2023"]["state"], "released")
        self.assertEqual(state["myia-web1"]["state"], "active")

    def test_result_releases_claim(self):
        # le protocole worker livre "[CLAIMED] by ..." puis "[RESULT] ..." --
        # si RESULT ne ferme pas, la machine garde un faux verrou 24h
        # (reproduit sur le stock live #3626, review #3680 bloquant 1)
        comments = [
            comment("[CLAIMED] myia-po-2023 -- start", T0),
            comment("[RESULT] myia-po-2023 -- PR #1 delivered, SHA abc123", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2023"]["state"], "released")

    def test_backticked_done_releases_claim(self):
        # #3826: un commentaire de libération dont le marqueur est décoré de
        # backticks — "`[DONE] myia-po-XXXX …`" — doit fermer le claim. Rouge sur
        # la regex pré-fix (marqueur non détecté, verrou fantôme jusqu'à --release).
        comments = [
            comment("[CLAIMED] myia-po-2023 -- start", T0),
            comment("`[DONE] myia-po-2023 -- shipped`", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2023"]["state"], "released")

    def test_status_comment_citing_claims_neither_refreshes_nor_reopens(self):
        # #4818 défaut 2, sens ouverture : le claim d'origine garde son createdAt
        # serveur ET sa ligne de preuve -- la citation ne rajeunit rien.
        original_line = "[CLAIMED] myia-po-2024:roo-extensions -- start"
        status_body = (
            "État des claims :\n"
            "- `[CLAIMED]` **myia-po-2024:roo-extensions** à 08:31:43Z\n"
            "- `[CLAIMED]` **myia-po-2028:roo-extensions** à 10:14:56Z\n"
        )
        state = reduce_claims([
            comment(original_line, T0),
            comment(status_body, T0 + timedelta(hours=3)),
        ])
        self.assertEqual(state["myia-po-2024:roo-extensions"]["state"], "active")
        self.assertEqual(state["myia-po-2024:roo-extensions"]["since"], T0)
        self.assertEqual(state["myia-po-2024:roo-extensions"]["line"], original_line)
        self.assertNotIn("myia-po-2028:roo-extensions", state)

    def test_status_comment_citing_release_does_not_free_active_claim(self):
        # #4818 défaut 2, sens libération : citer un [RELEASED] dans une
        # énumération multi-marqueurs ne ferme pas le claim actif cité.
        status_body = (
            "État des claims :\n"
            "- `[RELEASED]` **myia-po-2024:roo-extensions** à 08:31:43Z\n"
            "- `[CLAIMED]` **myia-po-2028:roo-extensions** à 10:14:56Z\n"
        )
        state = reduce_claims([
            comment("[CLAIMED] myia-po-2024:roo-extensions -- start", T0),
            comment(status_body, T0 + timedelta(hours=3)),
        ])
        self.assertEqual(state["myia-po-2024:roo-extensions"]["state"], "active")
        self.assertNotIn("myia-po-2028:roo-extensions", state)

    def test_worker_hold_line_keeps_claim_after_result(self):
        # #4000 (02/10): the worker's "do not redispatch" verdicts (rescue branch,
        # BLOCKED, FAIL with artifacts) start with [RESULT], which releases. The
        # worker now re-opens on a LATER line of the same comment: last marker wins.
        body = (
            "[RESULT] myia-po-2025: PASS — completed, but submodule work was PRESERVED "
            "on a rescue branch — review required, do not redispatch\n\n"
            "[RESCUE_BRANCH] #3944 phantom-pointer guard preserved real submodule work.\n"
            "- `worker-rescue/github-4000-x`@143ea41d in mcps/internal\n\n"
            "[CLAIMED] myia-po-2025 -- held: work above awaits recovery/review; "
            "do not re-take without asking myia-po-2025 or the coordinator"
        )
        comments = [
            comment("[CLAIMED] by claude on myia-po-2025 at 2026-10-02T04:40", T0),
            comment(body, T0 + timedelta(minutes=22)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2025"]["state"], "active")
        blocking, _, _ = classify(state, "myia-web2", 24, now=T0 + timedelta(minutes=40))
        self.assertEqual([b[0] for b in blocking], ["myia-po-2025"])

    def test_result_releases_only_own_machine(self):
        comments = [
            comment("[CLAIMED] myia-po-2023 -- a", T0),
            comment("[CLAIMED] myia-web1 -- b", T0 + timedelta(minutes=5)),
            comment("[RESULT] myia-po-2023 -- a shipped", T0 + timedelta(hours=2)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2023"]["state"], "released")
        self.assertEqual(state["myia-web1"]["state"], "active")

    def test_result_scanned_as_event_and_decoration_tolerant(self):
        for body in (
            "[RESULT] myia-po-2023 -- shipped",
            "**[RESULT] myia-po-2023 -- shipped**",
            "## [RESULT] myia-po-2023 -- shipped",
            "`[RESULT] myia-po-2023 -- shipped`",  # #3826
        ):
            events = list(scan_comment_events(body))
            self.assertEqual([e[0] for e in events], ["RESULT"], body)
            self.assertEqual(events[0][1], "myia-po-2023", body)

    def test_result_mentioned_in_prose_is_not_event(self):
        body = (
            "[CLAIMED] myia-po-2023 -- start\n"
            "Delivered, see the `[RESULT]` convention in the rules.\n"  # prose
        )
        events = [e[0] for e in scan_comment_events(body)]
        self.assertEqual(events, ["CLAIMED"])

    def test_lane_scoped_claim_release_roundtrip(self):
        # #4114 : pose et levée sous la MÊME identité lane se suivent.
        comments = [
            comment("[CLAIMED] myia-po-2026:roo-extensions -- start", T0),
            comment("[RELEASED] myia-po-2026:roo-extensions -- shipped", T0 + timedelta(hours=1)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "released")

    def test_legacy_release_does_not_close_lane_claim(self):
        # #4114 fail-closed : une levée au format historique (machine seule)
        # ne libère PAS un verrou posé sous identité lane -- le releaser sans
        # suffixe n'est pas prouvé être la lane qui a posé le verrou.
        comments = [
            comment("[CLAIMED] myia-po-2026:roo-extensions -- start", T0),
            comment("[DONE] myia-po-2026 -- shipped", T0 + timedelta(hours=1)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "active")
        # ... et la clé legacy, distincte, n'existe pas (close sans open = no-op)
        self.assertNotIn("myia-po-2026", state)


class TestWorkerProducerLaneMarkers(unittest.TestCase):
    """#4114 côté producteur : start-claude-worker.ps1 pose désormais ses
    marqueurs GitHub au format lane machine:workspace.

    Avant le fix, le worker écrivait "[CLAIMED] by claude on <machine>" —
    machine seule. Le garde (#4114/#4122) classe ce format LEGACY_CLAIM :
    fail-closed FOREIGN pour toute lane de la même machine (préjudice mesuré
    20/10 sur #4247 : le siège désigné était verrouillé par une machine hors
    d'état de traiter l'issue). Ces tests caractérisent l'interaction du
    NOUVEAU format producteur avec le garde inchangé.
    """

    def test_worker_lane_claim_is_own_lane_not_legacy(self):
        # Le claim worker lane-suffixé vu par SA lane : reprise, aucun
        # avertissement LEGACY — le format produit est enfin consommable.
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-10-22T05:00:00Z",
                T0,
            )
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "active")
        blocking, warnings, notes = classify(
            state, "myia-po-2026:roo-extensions", 24.0, now=T0 + timedelta(hours=2)
        )
        self.assertEqual((blocking, warnings), ([], []))
        self.assertEqual(len(notes), 1)

    def test_worker_lane_claim_same_machine_other_workspace_is_foreign(self):
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026:CoursIA-2 at 2026-10-22T05:00:00Z",
                T0,
            )
        ]
        state = reduce_claims(comments)
        blocking, warnings, _n = classify(
            state, "myia-po-2026:roo-extensions", 24.0, now=T0 + timedelta(hours=2)
        )
        self.assertEqual([b[0] for b in blocking], ["myia-po-2026:CoursIA-2"])
        # le claim PORTE un workspace : foreign simple, pas de LEGACY
        self.assertEqual([w for w in warnings if "LEGACY" in w], [])

    def test_worker_machine_only_claim_is_still_legacy_foreign(self):
        # Caractérisation du défaut producteur (pré-fix) : le format machine
        # seul reste fail-closed FOREIGN pour les lanes de SA machine.
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026 at 2026-10-22T05:00:00Z", T0
            )
        ]
        state = reduce_claims(comments)
        blocking, warnings, _n = classify(
            state, "myia-po-2026:roo-extensions", 24.0, now=T0 + timedelta(hours=2)
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(
            len([w for w in warnings if w.startswith("LEGACY_CLAIM")]), 1
        )

    def test_worker_result_with_lane_token_closes_lane_claim(self):
        # Le [RESULT] du worker porte désormais le même token lane que son
        # [CLAIMED] : fermeture effective (sinon faux verrou 24h).
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-10-22T05:00:00Z",
                T0,
            ),
            comment(
                "[RESULT] myia-po-2026:roo-extensions: PASS — PR created: "
                "https://github.com/jsboige/roo-extensions/pull/9999",
                T0 + timedelta(hours=1),
            ),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "released")

    def test_worker_hold_line_lane_token_reopens_after_result(self):
        # Hold #4000 au format lane : la ligne [CLAIMED] POSTÉRIEURE au
        # [RESULT] ré-ouvre le verrou sous l'identité lane.
        body = (
            "[RESULT] myia-po-2026:roo-extensions: FAIL — run terminal en échec, "
            "mais artefacts livrés\n\n"
            "[CLAIMED] myia-po-2026:roo-extensions -- held: work above awaits "
            "recovery/review; do not re-take without asking "
            "myia-po-2026:roo-extensions or the coordinator"
        )
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-10-22T05:00:00Z",
                T0,
            ),
            comment(body, T0 + timedelta(minutes=22)),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "active")

    def test_worker_released_with_lane_token_frees_lane_claim(self):
        comments = [
            comment(
                "[CLAIMED] by claude on myia-po-2026:roo-extensions at 2026-10-22T05:00:00Z",
                T0,
            ),
            comment(
                "[RELEASED] by claude on myia-po-2026:roo-extensions — race "
                "condition detected, yielding to other claimer.",
                T0 + timedelta(minutes=5),
            ),
        ]
        state = reduce_claims(comments)
        self.assertEqual(state["myia-po-2026:roo-extensions"]["state"], "released")


class TestClassify(unittest.TestCase):
    def _state(self, machine, since):
        return {machine: {"state": "active", "since": since, "line": "[CLAIMED] x"}}

    def test_other_machine_within_threshold_blocks(self):
        blocking, warnings, notes = classify(
            self._state("myia-po-2025", T0), "myia-po-2026", 24.0, now=T0 + timedelta(hours=2)
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(blocking[0][0], "myia-po-2025")
        self.assertEqual((warnings, notes), ([], []))

    def test_other_machine_stale_warns_not_blocks(self):
        blocking, warnings, notes = classify(
            self._state("myia-po-2025", T0), "myia-po-2026", 24.0, now=T0 + timedelta(hours=30)
        )
        self.assertEqual(blocking, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("STALE_CLAIM myia-po-2025", warnings[0])
        self.assertEqual(notes, [])

    def test_own_claim_is_resume(self):
        blocking, warnings, notes = classify(
            self._state("myia-po-2026", T0), "myia-po-2026", 24.0, now=T0 + timedelta(hours=2)
        )
        self.assertEqual((blocking, warnings), ([], []))
        self.assertEqual(len(notes), 1)
        self.assertIn("resuming", notes[0])

    def test_unowned_claim_blocks_fail_closed(self):
        blocking, _w, _n = classify(
            self._state(None, T0), "myia-po-2026", 24.0, now=T0 + timedelta(minutes=10)
        )
        self.assertEqual(len(blocking), 1)
        self.assertIn("UNOWNED", blocking[0][0])

    def test_unowned_claim_never_goes_stale(self):
        # La sentinelle n'a pas de péremption : au-delà du seuil elle bloque
        # encore, là où un claim nommé passerait en STALE_CLAIM.
        blocking, warnings, _n = classify(
            self._state(None, T0), "myia-po-2026", 24.0, now=T0 + timedelta(hours=72)
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(warnings, [])

    def test_released_claim_never_blocks(self):
        state = {"myia-po-2025": {"state": "released", "since": T0, "line": "x"}}
        blocking, warnings, notes = classify(
            state, "myia-po-2026", 24.0, now=T0 + timedelta(hours=1)
        )
        self.assertEqual((blocking, warnings, notes), ([], [], []))


class TestClassifyLaneIdentity(unittest.TestCase):
    """#4114 : l'identité de claim est la lane machine[:workspace].

    AC de l'issue : même machine + même workspace = self ; même machine +
    workspace différent = foreign ; machine différente = foreign ; claim
    legacy sans workspace vu d'une lane de sa machine = foreign +
    avertissement (fail-closed).
    """

    def _state(self, lane, since=T0):
        return {lane: {"state": "active", "since": since, "line": "[CLAIMED] x"}}

    def test_same_machine_same_workspace_is_self(self):
        blocking, warnings, notes = classify(
            self._state("myia-po-2026:roo-extensions"),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual((blocking, warnings), ([], []))
        self.assertEqual(len(notes), 1)
        self.assertIn("resuming", notes[0])

    def test_same_machine_different_workspace_is_foreign(self):
        # Deux lanes partagent une machine : seul le workspace les distingue.
        blocking, warnings, notes = classify(
            self._state("myia-po-2026:CoursIA-2"),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(blocking[0][0], "myia-po-2026:CoursIA-2")
        self.assertEqual(notes, [])
        # foreign "simple" : pas de warning LEGACY (le claim porte un workspace)
        self.assertEqual([w for w in warnings if "LEGACY" in w], [])

    def test_different_machine_is_foreign(self):
        blocking, _w, notes = classify(
            self._state("myia-po-2025:roo-extensions"),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(notes, [])

    def test_legacy_claim_without_workspace_is_foreign_fail_closed(self):
        # AC #4114 : un claim pré-#4114 (machine seule) vu d'une lane de SA
        # machine est un TIERS -- on ne sait pas quelle lane l'a posé.
        blocking, warnings, notes = classify(
            self._state("myia-po-2026"),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(blocking[0][0], "myia-po-2026")
        self.assertEqual(notes, [])
        legacy = [w for w in warnings if w.startswith("LEGACY_CLAIM")]
        self.assertEqual(len(legacy), 1)
        self.assertIn("myia-po-2026", legacy[0])

    def test_legacy_agent_seeing_workspace_claim_is_foreign_too(self):
        # Converse : l'agent sans workspace (machine seule) face à un claim
        # lane de sa machine -- même fail-closed.
        blocking, warnings, _n = classify(
            self._state("myia-po-2026:roo-extensions"),
            "myia-po-2026",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual(len(blocking), 1)
        self.assertEqual(len([w for w in warnings if w.startswith("LEGACY_CLAIM")]), 1)

    def test_both_legacy_same_machine_is_self(self):
        # Compat : agent ET claim au format historique machine seule -- le
        # guard d'origine (pré-#4114) doit garder sa sémantique de reprise.
        blocking, warnings, notes = classify(
            self._state("myia-po-2026"),
            "myia-po-2026",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual((blocking, warnings), ([], []))
        self.assertEqual(len(notes), 1)
        self.assertIn("resuming", notes[0])

    def test_legacy_claim_past_threshold_is_stale_not_blocking(self):
        # La péremption domine le fail-closed : un claim legacy de 30 h ne
        # bloque plus (STALE), le claimant pose son propre [CLAIMED].
        blocking, warnings, _n = classify(
            self._state("myia-po-2026", since=T0 - timedelta(hours=30)),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0,
        )
        self.assertEqual(blocking, [])
        self.assertEqual(len([w for w in warnings if w.startswith("STALE_CLAIM")]), 1)
        self.assertEqual(len([w for w in warnings if w.startswith("LEGACY_CLAIM")]), 1)

    def test_lane_comparison_is_case_insensitive(self):
        # Le workspace en casse différente désigne la MÊME lane (la casse y
        # est de l'affichage, pas de l'identité).
        blocking, _w, notes = classify(
            self._state("myia-po-2026:Roo-Extensions"),
            "myia-po-2026:roo-extensions",
            24.0,
            now=T0 + timedelta(hours=2),
        )
        self.assertEqual(blocking, [])
        self.assertEqual(len(notes), 1)
        self.assertIn("resuming", notes[0])


class TestLaneIdentityHelpers(unittest.TestCase):
    """default_agent / detect_workspace (#4114) : composition de la lane."""

    def test_detect_workspace_walks_up_to_git_toplevel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "my-repo"
            (root / "sub" / "dir").mkdir(parents=True)
            (root / ".git").mkdir()
            with patch("check_issue_claim.Path.cwd", return_value=root / "sub" / "dir"):
                self.assertEqual(detect_workspace(), "my-repo")

    def test_detect_workspace_empty_outside_any_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("check_issue_claim.Path.cwd", return_value=Path(tmp)):
                self.assertEqual(detect_workspace(), "")

    def test_detect_workspace_resolves_linked_worktree_gitfile(self):
        # #4122 review : dans un worktree lié, `.git` est un FICHIER (pointeur
        # gitdir). L'identité doit rester celle du checkout principal -- sinon
        # le re-check pré-livraison depuis le worktree voit « un autre
        # workspace » et bloque sur son PROPRE claim.
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "roo-extensions"
            wt = main / ".claude" / "worktrees" / "wt-4114-claim-lane-id"
            wt.mkdir(parents=True)
            (main / ".git").mkdir()
            (wt / ".git").write_text(
                f"gitdir: {main / '.git' / 'worktrees' / 'wt-4114-claim-lane-id'}",
                encoding="utf-8",
            )
            with patch("check_issue_claim.Path.cwd", return_value=wt):
                self.assertEqual(detect_workspace(), "roo-extensions")

    def test_detect_workspace_submodule_pointer_falls_through(self):
        # Pointeur sans segment worktrees (submodule `.git/modules/<name>`)
        # : non résolu vers un toplevel, la remontée continue et atteint le
        # dépôt parent.
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "roo-extensions"
            sub = main / "mcps" / "internal"
            sub.mkdir(parents=True)
            (main / ".git").mkdir()
            (sub / ".git").write_text(
                f"gitdir: {main / '.git' / 'modules' / 'internal'}",
                encoding="utf-8",
            )
            with patch("check_issue_claim.Path.cwd", return_value=sub):
                self.assertEqual(detect_workspace(), "roo-extensions")

    def test_detect_workspace_unparseable_gitfile_falls_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "roo-extensions"
            stray = main / "tools"
            stray.mkdir(parents=True)
            (main / ".git").mkdir()
            (stray / ".git").write_text("garbage", encoding="utf-8")
            with patch("check_issue_claim.Path.cwd", return_value=stray):
                self.assertEqual(detect_workspace(), "roo-extensions")

    def test_default_agent_composes_machine_and_workspace(self):
        with patch.dict(os.environ, {"COMPUTERNAME": "MYIA-WEB2"}):
            # workspace case-preserved : tel que passé/détecté
            self.assertEqual(default_agent("roo-extensions"), "myia-web2:roo-extensions")

    def test_default_agent_empty_workspace_degrades_to_machine(self):
        with patch.dict(os.environ, {"COMPUTERNAME": "MYIA-WEB2"}):
            self.assertEqual(default_agent(""), "myia-web2")

    def test_default_agent_none_off_fleet(self):
        with patch.dict(os.environ, {"COMPUTERNAME": "WIN-QM11U56L393"}):
            self.assertIsNone(default_agent("roo-extensions"))


class TestMain(unittest.TestCase):
    def setUp(self):
        # #5494: --claim / --release ask the hidden-account guard before posting.
        # The guard has its own tests (TestHiddenAccountGuard); the ledger tests
        # patch post_comment and must reach neither gh nor the network.
        guard = patch("check_issue_claim.hidden_account_refusal", return_value=None)
        guard.start()
        self.addCleanup(guard.stop)

    def _issue(self, comments, state="OPEN"):
        return {"number": 123, "state": state, "comments": comments}

    def test_blocked_exit_1(self):
        issue = self._issue([comment("[CLAIMED] myia-po-2025 -- on it", T0)])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 1)

    def test_claim_refuses_foreign_active_claim_without_posting(self):
        # #4818 défaut 1 : --claim doit appliquer LA MÊME garde que le mode
        # vérification -- exit 1 et aucun POST -- pas poster par-dessus.
        issue = self._issue([comment("[CLAIMED] myia-po-2025 -- on it", T0)])
        poster = Mock()
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with patch("check_issue_claim.post_comment", poster):
                    with contextlib.redirect_stdout(out):
                        rc = main([
                            "123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026",
                            "--claim", "taking the grain",
                        ])
        self.assertEqual(rc, 1)
        poster.assert_not_called()
        self.assertIn("BLOCKED", out.getvalue())
        self.assertIn(
            "Another lane holds an active claim", out.getvalue()
        )

    def test_claim_allows_own_active_claim_and_posts(self):
        # Reprise : le claim de SA propre lane reste une autorisation de poster.
        issue = self._issue([
            comment("[CLAIMED] myia-po-2026:roo-extensions -- mine", T0)
        ])
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with patch("check_issue_claim.post_comment", poster):
                    rc = main([
                        "123", "--repo", DEFAULT_REPO,
                        "--agent", "myia-po-2026:roo-extensions",
                        "--claim", "resuming",
                    ])
        self.assertEqual(rc, 0)
        poster.assert_called_once()

    def test_claim_allows_stale_foreign_claim_and_posts(self):
        # Péremption : un claim étranger > seuil ne bloque pas la pose, avec
        # le même avertissement STALE_CLAIM que le mode vérification.
        issue = self._issue([comment("[CLAIMED] myia-po-2025 -- on it", T0)])
        poster = Mock()
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch(
                "check_issue_claim.now_utc",
                return_value=T0 + timedelta(hours=30),
            ):
                with patch("check_issue_claim.post_comment", poster):
                    with contextlib.redirect_stdout(out):
                        rc = main([
                            "123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026",
                            "--claim", "taking over the stale grain",
                        ])
        self.assertEqual(rc, 0)
        poster.assert_called_once()
        self.assertIn("STALE_CLAIM", out.getvalue())

    def test_claim_refuses_closed_issue_without_posting(self):
        issue = self._issue([], state="CLOSED")
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.post_comment", poster):
                rc = main([
                    "123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026",
                    "--claim", "too late",
                ])
        self.assertEqual(rc, 1)
        poster.assert_not_called()

    def test_foreign_block_does_not_print_unowned_hint(self):
        # #4481 (02/11) : un claim étranger qui parse vers une lane est un
        # état SAIN -- le hint "unowned marker" affiché aussi sur ce chemin a
        # été lu par le coordinateur comme un marqueur à réparer. Il ne doit
        # s'afficher que pour la sentinelle <UNOWNED>.
        issue = self._issue([comment("[CLAIMED] myia-po-2025 -- on it", T0)])
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with contextlib.redirect_stdout(out):
                    rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 1)
        self.assertIn("BLOCKED", out.getvalue())
        self.assertNotIn("Repair hint (unowned marker)", out.getvalue())

    def test_unowned_block_prints_repair_hint(self):
        # Un marqueur sans lane (sentinelle <UNOWNED>) garde son hint de
        # réparation -- c'est le seul cas où le geste s'applique.
        issue = self._issue([comment("[CLAIMED] -- fixing the thing", T0)])
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with contextlib.redirect_stdout(out):
                    rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 1)
        self.assertIn("Repair hint (unowned marker)", out.getvalue())

    def test_unowned_repair_hint_names_the_release_line_first(self):
        # Mesuré 13/11 : le hint ne nommait que le re-post d'un [CLAIMED] bien
        # formé, qui laisse l'entrée sans propriétaire active. Le geste
        # complet commence par un [RELEASED] sans nom de machine.
        issue = self._issue([comment("[CLAIMED] -- fixing the thing", T0)])
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with contextlib.redirect_stdout(out):
                    main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        hint = out.getvalue()
        self.assertIn("[RELEASED]", hint)
        self.assertIn("NO machine name", hint)
        self.assertLess(hint.index("[RELEASED]"), hint.index("[CLAIMED] <machine"))

    def test_following_the_repair_hint_unblocks(self):
        # Bout en bout : marqueur sans propriétaire, puis les deux lignes du
        # hint dans l'ordre -> la lane qui a re-posé son claim repart.
        issue = self._issue([
            comment("[CLAIMED] -- fixing the thing", T0),
            comment("[RELEASED] unowned marker closed by its author", T0 + timedelta(minutes=5)),
            comment("[CLAIMED] myia-po-2026 -- fixing the thing", T0 + timedelta(minutes=6)),
        ])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)

    def test_the_old_half_gesture_stays_blocked(self):
        # Témoin du défaut : le seul geste que l'ancien hint nommait (un
        # [CLAIMED] bien formé, sans fermer l'entrée sans propriétaire) laisse
        # l'issue bloquée, y compris pour la lane qui vient de le poser.
        issue = self._issue([
            comment("[CLAIMED] -- fixing the thing", T0),
            comment("[CLAIMED] myia-po-2026 -- fixing the thing", T0 + timedelta(minutes=6)),
        ])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 1)

    def test_clear_exit_0(self):
        issue = self._issue([])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)

    def test_resuming_exit_0(self):
        issue = self._issue([comment("[CLAIMED] myia-po-2026 -- mine", T0)])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)

    def test_result_releases_block_end_to_end(self):
        # reproduction #3626 : une AUTRE machine a livre via [RESULT] --
        # le check doit rendre la voie libre (exit 0), pas bloquer 24h
        issue = self._issue([
            comment("[CLAIMED] myia-po-2025 -- on it", T0),
            comment("[RESULT] myia-po-2025 -- delivered PR #99", T0 + timedelta(hours=1)),
        ])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=2)):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)

    def test_closed_issue_blocked_exit_1(self):
        issue = self._issue([], state="CLOSED")
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 1)

    def test_gh_failure_exit_2(self):
        with patch(
            "check_issue_claim.fetch_issue",
            side_effect=RuntimeError("gh failed: no network"),
        ):
            rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 2)

    def test_workspace_flag_composes_agent_and_resumes_own_lane(self):
        # #4114 : sans --agent, l'identité se compose COMPUTERNAME + --workspace ;
        # le claim de SA propre lane est une reprise (exit 0), pas un blocage.
        issue = self._issue([
            comment("[CLAIMED] myia-web2:roo-extensions -- mine", T0)
        ])
        with patch.dict("os.environ", {"COMPUTERNAME": "MYIA-WEB2"}):
            with patch("check_issue_claim.fetch_issue", return_value=issue):
                with patch(
                    "check_issue_claim.now_utc",
                    return_value=T0 + timedelta(hours=1),
                ):
                    rc = main(
                        ["123", "--repo", DEFAULT_REPO, "--workspace", "roo-extensions"]
                    )
        self.assertEqual(rc, 0)

    def test_workspace_flag_same_machine_other_workspace_blocks(self):
        # Miroir : même machine, autre workspace -> claim étranger, exit 1.
        issue = self._issue([
            comment("[CLAIMED] myia-web2:CoursIA-2 -- other lane", T0)
        ])
        with patch.dict("os.environ", {"COMPUTERNAME": "MYIA-WEB2"}):
            with patch("check_issue_claim.fetch_issue", return_value=issue):
                with patch(
                    "check_issue_claim.now_utc",
                    return_value=T0 + timedelta(hours=1),
                ):
                    rc = main(
                        ["123", "--repo", DEFAULT_REPO, "--workspace", "roo-extensions"]
                    )
        self.assertEqual(rc, 1)


def gh_router(graphql, issue_state, comments):
    """Fake `_gh_exec` routing on the CALL SHAPE, unlike gh_stub which routes
    on the repo: one fetch fires several different gh invocations, each with
    its own outcome.

    graphql     : (returncode, stdout, stderr) for `gh issue ...` -- GraphQL.
                  REST-native code never makes one (#4150); tests route the
                  GRAPHQL_LIMITED sentinel there so a surviving GraphQL leg
                  fails the test instead of passing silently.
    issue_state : outcome for `gh api repos/<repo>/issues/<n>`
    comments    : outcome for `gh api repos/<repo>/issues/<n>/comments`

    Records every call in `calls` so a test can prove the REST legs ran and
    no GraphQL leg was attempted.
    """

    def _exec(args):
        _exec.calls.append(list(args))
        if args and args[0] == "issue":
            return graphql
        if any(a.endswith("/comments") for a in args):
            return comments
        return issue_state

    _exec.calls = []
    return _exec


GRAPHQL_LIMITED = (
    1,
    "",
    "gh: GraphQL: API rate limit exceeded (HTTP 403)",
)
REST_OTHER_ERROR = (1, "", "gh: connection reset by peer (HTTP 500)")


class TestFetchIssueRestNative(unittest.TestCase):
    """#4150 grain 1 (#4604 doctrine): the read leg is REST-only -- zero
    GraphQL points per check. The claim guard runs at every pre-edit check
    and every --claim; its GraphQL leg was the fleet's hottest consumer."""

    def _rest_ok(self, bodies=(), state="open"):  # real REST shape (#3909)
        lines = "".join(
            '{"createdAt":"%s","body":%s}\n'
            % (iso(T0 + timedelta(hours=i)), json.dumps(body))
            for i, body in enumerate(bodies)
        )
        return (0, '{"state":"%s"}' % state, ""), (0, lines, "")

    def test_happy_path_never_touches_graphql(self):
        # GRAPHQL_LIMITED as sentinel: had a GraphQL primary survived the
        # migration, this call would fail limited and the test would go red.
        state_out, comments_out = self._rest_ok(["[CLAIMED] myia-po-2025 -- on it"])
        stub = gh_router(GRAPHQL_LIMITED, state_out, comments_out)
        with patch("check_issue_claim._gh_exec", stub):
            issue = fetch_issue("123", DEFAULT_REPO)
        self.assertEqual(issue["state"], "OPEN")
        self.assertEqual(len(issue["comments"]), 1)
        self.assertEqual(issue["comments"][0]["body"], "[CLAIMED] myia-po-2025 -- on it")
        self.assertIn("createdAt", issue["comments"][0])  # reducer shape preserved
        # both REST legs ran, and NO GraphQL leg was attempted at all
        self.assertTrue(any(a[0] == "api" for a in stub.calls))
        self.assertEqual(sum(1 for a in stub.calls if a and a[0] == "issue"), 0)

    def test_error_propagates_no_second_api(self):
        # There is no fallback to skip anymore: ANY failure (network, auth,
        # 5xx, limit) surfaces as-is -- fail-closed, exit 2 upstream.
        stub = gh_router(GRAPHQL_LIMITED, REST_OTHER_ERROR, (0, "", ""))
        with patch("check_issue_claim._gh_exec", stub):
            with self.assertRaises(RuntimeError):
                fetch_issue("123", DEFAULT_REPO)
        self.assertEqual(len(stub.calls), 1)  # failed state leg only

    def test_rest_limited_stays_fail_closed(self):
        stub = gh_router(GRAPHQL_LIMITED, (1, "", "gh: API rate limit exceeded (HTTP 403)"), (0, "", ""))
        with patch("check_issue_claim._gh_exec", stub):
            with self.assertRaises(RuntimeError):
                fetch_issue("123", DEFAULT_REPO)


class TestPostCommentRestNative(unittest.TestCase):
    """#4150 grain 1 (#4604 doctrine): the write leg is REST-only. A claim
    must be POSTable whenever the guard can READ -- both now share the core
    budget, so the 2026-10-09 failure mode (read CLEAR / claim dead on
    GraphQL) cannot recur by construction."""

    @staticmethod
    def _posts(calls):
        return [a for a in calls if a[1:3] == ["--method", "POST"]]

    def test_happy_path_is_single_rest_post(self):
        # GRAPHQL_LIMITED as sentinel: any surviving `gh issue comment` leg
        # would fail limited and turn this test red.
        stub = gh_router(GRAPHQL_LIMITED, (0, "{}", ""), (0, '{"id": 1}', ""))
        with patch("check_issue_claim._gh_exec", stub):
            post_comment("123", DEFAULT_REPO, "[CLAIMED] myia-po-2025 -- on it")
        self.assertEqual(len(stub.calls), 1)
        self.assertEqual(stub.calls[0][0], "api")
        posts = self._posts(stub.calls)
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            posts[0][3], f"repos/{DEFAULT_REPO}/issues/123/comments"
        )
        # the marker survives verbatim
        self.assertEqual(posts[0][5], "body=[CLAIMED] myia-po-2025 -- on it")

    def test_post_error_raises_no_silent_claim(self):
        # The POST failing must surface (caller exits non-zero) -- never a
        # silent no-op that would let the caller believe it claimed.
        stub = gh_router(
            GRAPHQL_LIMITED,
            (0, "{}", ""),
            (1, "", "gh: API rate limit exceeded (HTTP 403)"),
        )
        with patch("check_issue_claim._gh_exec", stub):
            with self.assertRaises(RuntimeError):
                post_comment("123", DEFAULT_REPO, "[CLAIMED] myia-po-2025 -- on it")
        self.assertEqual(len(stub.calls), 1)


class TestRestNativeEndToEnd(unittest.TestCase):
    """main() reaches a MEASURED verdict through REST data only -- the
    GRAPHQL_LIMITED sentinel proves no GraphQL point was spent on the way."""

    def _run(self, bodies, state="open"):  # real REST shape (#3909)
        lines = "".join(
            '{"createdAt":"%s","body":%s}\n'
            % (iso(T0 + timedelta(hours=i)), json.dumps(body))
            for i, body in enumerate(bodies)
        )
        stub = gh_router(
            GRAPHQL_LIMITED,
            (0, '{"state":"%s"}' % state, ""),
            (0, lines, ""),
        )
        with patch("check_issue_claim._gh_exec", stub):
            with patch(
                "check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)
            ):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        return rc

    def test_blocked_via_rest_data(self):
        rc = self._run(["[CLAIMED] myia-po-2025 -- on it"])
        self.assertEqual(rc, 1)

    def test_clear_via_rest_data(self):
        rc = self._run([])
        self.assertEqual(rc, 0)


def gh_stub(per_repo):
    """Fake `_gh_exec` driven by a {repo: (returncode, stdout, stderr)} table.

    Patching the single gh seam keeps these tests OFF the network. The previous
    revision of this suite patched `fetch_issue` only, so the repo resolution
    added for #3768 reached out to GitHub for real -- green locally with an
    authenticated gh, red in CI, and 1000x slower either way.
    """

    def _exec(args):
        for repo, outcome in per_repo.items():
            if any(f"repos/{repo}/issues/" in a for a in args):
                return outcome
        raise AssertionError(f"unexpected gh call: {args}")

    return _exec


OK_ISSUE = (0, "issue\n", "")
OK_PR = (0, "pr\n", "")
NOT_FOUND = (1, "", "gh: Not Found (HTTP 404)")
RATE_LIMITED = (1, "", "gh: API rate limit exceeded for user ID 3159389 (HTTP 403)")


class TestClassifyNumber(unittest.TestCase):
    """A failed lookup must never be reported as an absence (#3768 follow-up)."""

    def _kind(self, outcome):
        with patch("check_issue_claim._gh_exec", gh_stub({DEFAULT_REPO: outcome})):
            return classify_number("123", DEFAULT_REPO)

    def test_issue(self):
        self.assertEqual(self._kind(OK_ISSUE), "issue")

    def test_pull_request(self):
        self.assertEqual(self._kind(OK_PR), "pr")

    def test_real_404_is_absent(self):
        self.assertEqual(self._kind(NOT_FOUND), "absent")

    def test_rate_limit_is_error_not_absent(self):
        # Le coeur du correctif : un 403 de limite secondaire n'est PAS un 404.
        self.assertEqual(self._kind(RATE_LIMITED), "error")

    def test_empty_stdout_is_error_not_absent(self):
        self.assertEqual(self._kind((0, "   \n", "")), "error")

    def test_non_404_mentioning_not_found_is_not_absent(self):
        # Regression : la regex matchait la PROSE en insensible a la casse, donc
        # n'importe quel message contenant "not found" -- y compris celui que ce
        # module produit lui-meme quand gh n'est pas lancable -- passait pour un
        # 404. Le code HTTP seul fait foi.
        self.assertEqual(
            self._kind((1, "", "gh: repository index not found (HTTP 500)")), "error"
        )

    def test_404_is_recognised_by_status_code_only(self):
        self.assertEqual(self._kind((1, "", "gh: quelque chose (HTTP 404)")), "absent")


class TestResolveRepo(unittest.TestCase):
    def _resolve(self, parent, submod):
        stub = gh_stub({DEFAULT_REPO: parent, SUBMODULE_REPO: submod})
        with patch("check_issue_claim._gh_exec", stub):
            return resolve_repo("123")

    def test_issue_in_parent_only(self):
        repo, note, code = self._resolve(OK_ISSUE, NOT_FOUND)
        self.assertEqual((repo, code), (DEFAULT_REPO, 0))
        self.assertEqual(note, "")

    def test_pr_in_parent_issue_in_submodule_is_the_3768_trap(self):
        repo, note, code = self._resolve(OK_PR, OK_ISSUE)
        self.assertEqual((repo, code), (SUBMODULE_REPO, 0))
        self.assertIn("PULL REQUEST", note)

    def test_issue_in_both_is_ambiguous_exit_3(self):
        repo, message, code = self._resolve(OK_ISSUE, OK_ISSUE)
        self.assertIsNone(repo)
        self.assertEqual(code, 3)
        self.assertIn("AMBIGUOUS", message)

    def test_absent_from_both_is_exit_2(self):
        repo, message, code = self._resolve(NOT_FOUND, NOT_FOUND)
        self.assertIsNone(repo)
        self.assertEqual(code, 2)

    def test_partial_failure_refuses_instead_of_guessing(self):
        # La regression que cette suite existe pour empecher : le parent repond
        # "issue", le submodule est en 403. Resoudre vers le parent ferait ecrire
        # le verrou sur le mauvais ticket -- exactement le degat de #3768.
        repo, message, code = self._resolve(OK_ISSUE, RATE_LIMITED)
        self.assertIsNone(repo)
        self.assertEqual(code, 2)
        self.assertIn(SUBMODULE_REPO, message)
        self.assertIn("not an absence", message)

    def test_partial_failure_on_the_other_side_too(self):
        repo, _message, code = self._resolve(RATE_LIMITED, OK_ISSUE)
        self.assertIsNone(repo)
        self.assertEqual(code, 2)


class TestUnrunnableGh(unittest.TestCase):
    """An environment failure must never borrow a measured verdict's exit code.

    `gh` absent from PATH used to raise OSError out of _gh_exec: traceback, and
    exit 1 -- which this tool's contract defines as "another machine holds the
    claim". A cron worker would read a broken PATH as a concurrent lock.
    """

    def test_classify_number_reports_error_not_absent(self):
        with patch("check_issue_claim.subprocess.run", side_effect=OSError(2, "not found")):
            self.assertEqual(classify_number("123", DEFAULT_REPO), "error")

    def test_resolution_path_exits_2(self):
        with patch("check_issue_claim.subprocess.run", side_effect=OSError(2, "not found")):
            self.assertEqual(main(["123", "--agent", "myia-po-2026"]), 2)

    def test_explicit_repo_path_also_exits_2(self):
        with patch("check_issue_claim.subprocess.run", side_effect=OSError(2, "not found")):
            rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 2)


class TestMainRepoResolution(unittest.TestCase):
    """main() must surface resolve_repo's exit code, not a fixed one."""

    def setUp(self):
        # #5494: same as TestMain -- the one --claim test here patches post_comment.
        guard = patch("check_issue_claim.hidden_account_refusal", return_value=None)
        guard.start()
        self.addCleanup(guard.stop)

    def test_mutation_under_auto_repo_says_which_ticket_it_targets(self):
        stub = gh_stub({DEFAULT_REPO: OK_PR, SUBMODULE_REPO: OK_ISSUE})
        # #4818: --claim now FETCHES the target issue before posting; the gh
        # stub above only speaks the --jq resolution protocol, so the fetch is
        # patched here -- this test is about the resolution note and target.
        issue = {"number": 980, "state": "OPEN", "comments": []}
        err = io.StringIO()
        with patch("check_issue_claim._gh_exec", stub):
            with patch("check_issue_claim.fetch_issue", return_value=issue):
                with patch("check_issue_claim.post_comment") as post:
                    with contextlib.redirect_stderr(err):
                        rc = main(["980", "--claim", "on it", "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)
        self.assertIn("this MUTATION targets", err.getvalue())
        self.assertIn(SUBMODULE_REPO, err.getvalue())
        self.assertEqual(post.call_args.args[1], SUBMODULE_REPO)

    def test_ambiguous_number_exits_3(self):
        stub = gh_stub({DEFAULT_REPO: OK_ISSUE, SUBMODULE_REPO: OK_ISSUE})
        with patch("check_issue_claim._gh_exec", stub):
            self.assertEqual(main(["123", "--agent", "myia-po-2026"]), 3)

    def test_unreadable_repo_exits_2_not_3(self):
        # Une panne gh rapportee en "3" enverrait l'operateur chercher une
        # collision de numerotation qui n'existe pas.
        stub = gh_stub({DEFAULT_REPO: OK_ISSUE, SUBMODULE_REPO: RATE_LIMITED})
        with patch("check_issue_claim._gh_exec", stub):
            self.assertEqual(main(["123", "--agent", "myia-po-2026"]), 2)

    def test_explicit_repo_makes_no_lookup_at_all(self):
        def explode(args):
            raise AssertionError("--repo was given; no resolution call expected")

        issue = {"number": 123, "state": "OPEN", "comments": []}
        with patch("check_issue_claim._gh_exec", explode):
            with patch("check_issue_claim.fetch_issue", return_value=issue):
                rc = main(["123", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"])
        self.assertEqual(rc, 0)


# --- #5109: scoped claim keys <issue>#<volet> ---------------------------------


class TestExtractVolet(unittest.TestCase):
    """The volet token lives on the MARKER line, like the lane (#4114)."""

    def test_volet_token_on_marker_line(self):
        self.assertEqual(
            extract_volet("[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- x"),
            "pt2",
        )

    def test_token_case_insensitive_written_form_kept(self):
        self.assertEqual(extract_volet("[CLAIMED] myia-po-2027 Volet:Pt-7 -- x"), "Pt-7")

    def test_no_volet_is_none(self):
        self.assertIsNone(extract_volet("[CLAIMED] myia-po-2027 -- x"))

    def test_first_volet_on_the_line_wins(self):
        self.assertEqual(
            extract_volet("[CLAIMED] myia-po-2027 volet:pt2 -- moved from volet:pt1"),
            "pt2",
        )


class TestScanScopedEvents(unittest.TestCase):
    def test_four_tuple_carries_the_volet(self):
        events = list(
            scan_scoped_events("[CLAIMED] myia-po-2027 volet:pt2 -- taking it")
        )
        self.assertEqual(
            events,
            [("CLAIMED", "myia-po-2027", "[CLAIMED] myia-po-2027 volet:pt2 -- taking it", "pt2")],
        )

    def test_legacy_scan_stays_three_tuples(self):
        # pick_idle_grain.py unpacks scan_comment_events as (marker, lane, line).
        events = list(scan_comment_events("[CLAIMED] myia-po-2027 volet:pt2 -- x"))
        self.assertEqual(len(events[0]), 3)
        self.assertEqual(events[0][:2], ("CLAIMED", "myia-po-2027"))

    def test_line_anchor_and_multi_marker_citation_rules_unchanged(self):
        body = (
            "- `[CLAIMED]` myia-po-2027 volet:pt2 at 08:31Z\n"
            "- `[RELEASED]` myia-po-2027 volet:pt2 at 09:00Z\n"
        )
        self.assertEqual(list(scan_scoped_events(body)), [])


class TestReduceScopedClaims(unittest.TestCase):
    def _state(self, *comments):
        return reduce_scoped_claims(list(comments))

    def test_scoped_claim_keyed_by_lane_and_volet(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- x", T0)
        )
        key = ("myia-po-2027:roo-extensions", "pt2")
        self.assertEqual(list(state), [key])
        self.assertEqual(state[key]["state"], "active")

    def test_whole_claim_supersedes_own_scoped_claims(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027 volet:pt2 -- a", T0),
            comment("[CLAIMED] myia-po-2027 volet:pt7 -- b", T0),
            comment("[CLAIMED] myia-po-2027 -- whole issue", T0 + timedelta(minutes=5)),
        )
        self.assertEqual(list(state), [("myia-po-2027", None)])
        self.assertEqual(state[("myia-po-2027", None)]["state"], "active")

    def test_volet_close_releases_only_that_volet(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027 volet:pt2 -- a", T0),
            comment("[CLAIMED] myia-po-2027 volet:pt7 -- b", T0),
            comment("[RELEASED] myia-po-2027 volet:pt2", T0 + timedelta(hours=1)),
        )
        self.assertEqual(state[("myia-po-2027", "pt2")]["state"], "released")
        self.assertEqual(state[("myia-po-2027", "pt7")]["state"], "active")

    def test_volet_close_does_not_close_the_whole_issue_claim(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027 -- whole", T0),
            comment("[RELEASED] myia-po-2027 volet:pt2", T0 + timedelta(hours=1)),
        )
        self.assertEqual(state[("myia-po-2027", None)]["state"], "active")

    def test_volet_close_does_not_close_another_lane(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2026 volet:pt2 -- theirs", T0),
            comment("[RELEASED] myia-po-2027 volet:pt2", T0 + timedelta(hours=1)),
        )
        self.assertEqual(state[("myia-po-2026", "pt2")]["state"], "active")

    def test_close_without_volet_releases_every_volet_of_the_lane(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027 volet:pt2 -- a", T0),
            comment("[CLAIMED] myia-po-2027 volet:pt7 -- b", T0),
            comment("[DONE] myia-po-2027 -- delivered", T0 + timedelta(hours=1)),
        )
        self.assertTrue(all(e["state"] == "released" for e in state.values()))

    def test_volet_identity_is_case_insensitive(self):
        state = self._state(
            comment("[CLAIMED] myia-po-2027 volet:PT2 -- a", T0),
            comment("[RELEASED] myia-po-2027 volet:pt2", T0 + timedelta(minutes=1)),
        )
        self.assertEqual(list(state), [("myia-po-2027", "PT2")])
        self.assertEqual(state[("myia-po-2027", "PT2")]["state"], "released")

    def test_whole_claim_view_unchanged_for_the_picker(self):
        # reduce_claims (whole-issue view) still sees a scoped claim as a lane
        # claim: the picker stays conservative, never reads a taken grain free.
        state = reduce_claims(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- x", T0)]
        )
        self.assertEqual(state["myia-po-2027"]["state"], "active")

    def test_whole_issue_view_stays_active_after_a_volet_release(self):
        # Review ai-01 10/12 (fail-open, blocking): the whole-issue view is a
        # projection of the scoped state -- a volet close must NOT free the
        # lane while another volet of it lives, else the default no-volet
        # path and pick_idle_grain.py read the grain FREE while it is worked.
        comments = [
            comment("[CLAIMED] myia-po-2027:roo-extensions volet:pt1 -- a", T0),
            comment(
                "[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- b",
                T0 + timedelta(minutes=5),
            ),
            comment(
                "[RELEASED] myia-po-2027:roo-extensions volet:pt1",
                T0 + timedelta(minutes=10),
            ),
        ]
        state = reduce_claims(comments)
        entry = state["myia-po-2027:roo-extensions"]
        self.assertEqual(entry["state"], "active")
        # pt1 is closed, pt2 is the only live volet -- it is also the freshest
        self.assertEqual(entry["since"], T0 + timedelta(minutes=5))

    def test_whole_issue_view_uses_the_freshest_live_volet(self):
        # Re-review ai-01 10/12 (blocking, second pass): projecting the OLDEST
        # active volet aged the lane past the staleness threshold while a volet
        # was freshly claimed, so the whole-issue path (default guard and
        # pick_idle_grain.py) read the grain available. Freshness of the lane
        # is the freshness of its freshest live volet.
        comments = [
            comment("[CLAIMED] myia-po-2027:roo-extensions volet:pt1 -- a", T0),
            comment(
                "[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- b",
                T0 + timedelta(hours=29),
            ),
        ]
        state = reduce_claims(comments)
        entry = state["myia-po-2027:roo-extensions"]
        self.assertEqual(entry["state"], "active")
        self.assertEqual(entry["since"], T0 + timedelta(hours=29))

    def test_fresh_volet_keeps_the_whole_issue_path_blocking(self):
        # The regression the review names: one stale volet plus one fresh
        # volet must stay BLOCKING, not degrade to STALE_CLAIM.
        comments = [
            comment("[CLAIMED] myia-po-2027:roo-extensions volet:pt1 -- a", T0),
            comment(
                "[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- b",
                T0 + timedelta(hours=29),
            ),
        ]
        state = reduce_claims(comments)
        blocking, warnings, _ = classify(
            state, "myia-po-2023", 24.0, now=T0 + timedelta(hours=30)
        )
        self.assertEqual(
            [b[0] for b in blocking], ["myia-po-2027:roo-extensions"]
        )
        self.assertEqual(warnings, [])


class TestClassifyVolet(unittest.TestCase):
    def _scoped(self, *comments):
        return reduce_scoped_claims(list(comments))

    def _classify(self, comments, agent, volet, hours=1.0):
        return classify_volet(
            self._scoped(*comments), agent, 24.0, volet, now=T0 + timedelta(hours=hours)
        )

    def test_foreign_same_volet_blocks(self):
        blocking, _, _ = self._classify(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)],
            "myia-po-2023", "pt2",
        )
        self.assertEqual([(b[0], b[1]) for b in blocking], [("myia-po-2027", "pt2")])

    def test_foreign_disjoint_volet_does_not_block(self):
        blocking, warnings, notes = self._classify(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)],
            "myia-po-2023", "pt7",
        )
        self.assertEqual((blocking, warnings, notes), ([], [], []))

    def test_foreign_whole_claim_blocks_every_volet(self):
        blocking, _, _ = self._classify(
            [comment("[CLAIMED] myia-po-2027 -- whole", T0)],
            "myia-po-2023", "pt7",
        )
        self.assertEqual([(b[0], b[1]) for b in blocking], [("myia-po-2027", None)])

    def test_volet_comparison_is_case_insensitive(self):
        blocking, _, _ = self._classify(
            [comment("[CLAIMED] myia-po-2027 volet:PT2 -- theirs", T0)],
            "myia-po-2023", "pt2",
        )
        self.assertEqual([(b[0], b[1]) for b in blocking], [("myia-po-2027", "PT2")])

    def test_own_same_volet_is_resume(self):
        blocking, _, notes = self._classify(
            [comment("[CLAIMED] myia-po-2023 volet:pt2 -- mine", T0)],
            "myia-po-2023", "pt2",
        )
        self.assertEqual(blocking, [])
        self.assertTrue(any("resuming" in n for n in notes))

    def test_own_disjoint_volet_is_not_blocking(self):
        blocking, _, notes = self._classify(
            [comment("[CLAIMED] myia-po-2023 volet:pt7 -- mine", T0)],
            "myia-po-2023", "pt2",
        )
        self.assertEqual(blocking, [])
        self.assertTrue(any("pt7" in n and "disjoint" in n for n in notes))

    def test_stale_foreign_same_volet_warns_not_blocks(self):
        blocking, warnings, _ = self._classify(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)],
            "myia-po-2023", "pt2", hours=30,
        )
        self.assertEqual(blocking, [])
        self.assertTrue(any(w.startswith("STALE_CLAIM myia-po-2027") for w in warnings))

    def test_unowned_marker_blocks_even_in_volet_mode(self):
        blocking, _, _ = self._classify(
            [comment("[CLAIMED] volet:pt2 -- orphan", T0)],
            "myia-po-2023", "pt2",
        )
        self.assertEqual(len(blocking), 1)
        self.assertTrue(str(blocking[0][0]).startswith("<UNOWNED"))


class TestMainVolet(unittest.TestCase):
    """End-to-end reproduction of the #5109 defect and its fix."""

    def setUp(self):
        # #5494: same as TestMain -- the claim/release tests patch post_comment.
        guard = patch("check_issue_claim.hidden_account_refusal", return_value=None)
        guard.start()
        self.addCleanup(guard.stop)

    def _issue(self, comments, state="OPEN"):
        return {"number": 2766, "state": state, "comments": comments}

    def test_own_whole_and_scoped_claims_are_both_rendered(self):
        issue = self._issue([
            comment("[CLAIMED] myia-po-2023:roo-extensions -- whole", T0),
            comment("[CLAIMED] myia-po-2023:roo-extensions volet:runner -- part",
                    T0 + timedelta(minutes=5)),
        ])
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue), \
             patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)), \
             contextlib.redirect_stdout(out):
            rc = main(["2766", "--repo", DEFAULT_REPO, "--agent",
                       "myia-po-2023:roo-extensions", "--volet", "runner"])
        self.assertEqual(rc, 0)
        self.assertIn("#2766 by myia-po-2023:roo-extensions", out.getvalue())
        self.assertIn("#2766#runner by myia-po-2023:roo-extensions", out.getvalue())

    def test_the_5109_repro_disjoint_volet_is_free(self):
        # po-2027 holds pt2; po-2023's pt7 check must not be blocked.
        issue = self._issue(
            [comment("[CLAIMED] myia-po-2027 -- volet:pt2 taking it", T0)]
        )
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main([
                    "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                    "--volet", "pt7",
                ])
        self.assertEqual(rc, 0)

    def test_same_volet_foreign_claim_blocks_with_the_scoped_key(self):
        issue = self._issue(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)]
        )
        out = io.StringIO()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with contextlib.redirect_stdout(out):
                    rc = main([
                        "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                        "--volet", "pt2",
                    ])
        self.assertEqual(rc, 1)
        self.assertIn("#2766#pt2", out.getvalue())

    def test_whole_issue_claim_still_blocks_scoped_work(self):
        # Pre-#5109 claims (and deliberate whole-issue locks) keep full force.
        issue = self._issue([comment("[CLAIMED] myia-po-2023 -- whole", T0)])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main([
                    "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026",
                    "--volet", "pt2",
                ])
        self.assertEqual(rc, 1)

    def test_no_volet_check_blocks_while_a_disjoint_volet_is_live(self):
        # Review ai-01 10/12 (fail-open, blocking): without --volet the guard
        # keeps the CONSERVATIVE whole-issue view -- a released volet must not
        # free the lane while another volet of it is still claimed.
        issue = self._issue([
            comment("[CLAIMED] myia-po-2027:roo-extensions volet:pt1 -- a", T0),
            comment(
                "[CLAIMED] myia-po-2027:roo-extensions volet:pt2 -- b",
                T0 + timedelta(minutes=5),
            ),
            comment(
                "[RELEASED] myia-po-2027:roo-extensions volet:pt1",
                T0 + timedelta(minutes=10),
            ),
        ])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main([
                    "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                ])
        self.assertEqual(rc, 1)

    def test_claim_posts_the_volet_marker(self):
        issue = self._issue([])
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0):
                with patch("check_issue_claim.post_comment", poster):
                    rc = main([
                        "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                        "--volet", "pt2", "--claim", "taking pt2",
                    ])
        self.assertEqual(rc, 0)
        body = poster.call_args.args[2]
        self.assertEqual(
            body.splitlines()[0], "[CLAIMED] myia-po-2023 volet:pt2 -- taking pt2"
        )

    def test_claim_refuses_a_same_volet_foreign_claim(self):
        issue = self._issue(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)]
        )
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with patch("check_issue_claim.post_comment", poster):
                    with contextlib.redirect_stdout(io.StringIO()):
                        rc = main([
                            "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                            "--volet", "pt2", "--claim", "taking pt2",
                        ])
        self.assertEqual(rc, 1)
        poster.assert_not_called()

    def test_claim_posts_on_a_disjoint_volet(self):
        issue = self._issue(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)]
        )
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                with patch("check_issue_claim.post_comment", poster):
                    rc = main([
                        "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                        "--volet", "pt7", "--claim", "taking pt7",
                    ])
        self.assertEqual(rc, 0)
        poster.assert_called_once()

    def test_release_posts_the_volet_marker(self):
        issue = self._issue([])
        poster = Mock()
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.post_comment", poster):
                rc = main([
                    "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                    "--volet", "pt2", "--release",
                ])
        self.assertEqual(rc, 0)
        body = poster.call_args.args[2]
        self.assertEqual(body.splitlines()[0], "[RELEASED] myia-po-2023 volet:pt2")

    def test_no_volet_flag_keeps_the_conservative_whole_issue_view(self):
        # Without --volet the guard cannot reason per volet: a scoped foreign
        # claim still reads as a lane claim -- fail-closed, never fail-open.
        issue = self._issue(
            [comment("[CLAIMED] myia-po-2027 volet:pt2 -- theirs", T0)]
        )
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
                rc = main(["2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023"])
        self.assertEqual(rc, 1)

    def test_malformed_volet_is_rejected_before_any_gh_call(self):
        issue = self._issue([])
        with patch("check_issue_claim.fetch_issue", return_value=issue):
            rc = main([
                "2766", "--repo", DEFAULT_REPO, "--agent", "myia-po-2023",
                "--volet", "pt 2", "--claim", "x",
            ])
        self.assertEqual(rc, 2)


class TestHiddenAccountGuard(unittest.TestCase):
    """#5494 (decision 8003220179): what a HIDDEN gh account posts is invisible to
    the other lanes -- a claim posted under it is a lock nobody sees. Before
    --claim / --release posts, ONE request WITHOUT a token on /users/<active login>:

      - 404                        -> refused, exit 65, nothing posted, and the
                                     message names an account that is shown;
      - 200                        -> the post runs, no warning;
      - any other answer, or none  -> the post runs, with ONE warning line on stderr
        (403 rate limit, no network, active login unreadable);
      - GH_AS_ALLOW_HIDDEN=1       -> forces, without any request;
      - check mode (a read) never asks.

    The HTTP answer is faked at `urllib.request.urlopen` -- the real request
    object is inspected: no Authorization header, a [bot] suffix percent-encoded.
    """

    LOGIN = "myia-po-2026"
    # --agent is always given: the default comes from COMPUTERNAME, which a CI runner
    # does not name after a fleet machine.
    AGENT = ["--repo", DEFAULT_REPO, "--agent", "myia-po-2026:roo-extensions"]
    CLAIM = ["5494", *AGENT, "--claim", "taking the grain"]
    RELEASE = ["5494", *AGENT, "--release"]

    def setUp(self):
        os.environ.pop("GH_AS_ALLOW_HIDDEN", None)
        self.addCleanup(os.environ.pop, "GH_AS_ALLOW_HIDDEN", None)
        self.issue = {"number": 5494, "state": "OPEN", "comments": []}
        self.poster = Mock()
        self.gh_calls = []

    def _run(self, argv, answers, login=LOGIN, gh_code=0):
        """main(argv) with the active gh login and the HTTP answers faked.

        `answers`: login -> "200" | "403" | ... | None (no answer). A login that
        is not a key answers 200 (the default of a shown account).
        Returns (rc, stderr, requests) -- requests = [(url, headers, timeout)].
        """
        requests = []

        def fake_gh_exec(args):
            self.gh_calls.append(list(args))
            if args[:2] == ["api", "user"]:
                return (gh_code, login + "\n", "") if gh_code == 0 else (gh_code, "", "gh: x")
            return (1, "", f"unexpected gh call: {args}")

        def fake_urlopen(request, timeout=None):
            url = request.full_url
            requests.append((url, dict(request.header_items()), timeout))
            answer = answers.get(urllib.parse.unquote(url.rsplit("/", 1)[-1]), "200")
            if answer is None:
                raise urllib.error.URLError("no network")
            if answer != "200":
                raise urllib.error.HTTPError(url, int(answer), answer, None, io.BytesIO())
            response = io.BytesIO(b"{}")
            response.status = 200
            return response

        err = io.StringIO()
        with patch("check_issue_claim._gh_exec", fake_gh_exec):
            with patch("urllib.request.urlopen", fake_urlopen):
                with patch("check_issue_claim.fetch_issue", return_value=self.issue):
                    with patch("check_issue_claim.post_comment", self.poster):
                        with contextlib.redirect_stdout(io.StringIO()):
                            with contextlib.redirect_stderr(err):
                                rc = main(argv)
        return rc, err.getvalue(), requests

    def test_claim_under_a_hidden_account_is_refused_with_65_and_nothing_is_posted(self):
        rc, err, requests = self._run(self.CLAIM, {self.LOGIN: "404"})
        self.assertEqual(rc, 65)
        self.poster.assert_not_called()
        self.assertIn("REFUSED (65): the active gh account 'myia-po-2026' is hidden", err)
        self.assertIn("GET /users/myia-po-2026 without a token answered 404", err)
        self.assertIn("Nothing was posted", err)

    def test_release_under_a_hidden_account_is_refused_the_same_way(self):
        rc, err, _requests = self._run(self.RELEASE, {self.LOGIN: "404"})
        self.assertEqual(rc, 65)
        self.poster.assert_not_called()
        self.assertIn("REFUSED (65)", err)

    def test_the_refusal_names_an_account_that_is_shown_because_it_was_measured(self):
        rc, err, requests = self._run(self.CLAIM, {self.LOGIN: "404"})
        self.assertEqual(rc, 65)
        self.assertIn(
            "Post under an account that is shown instead, e.g. 'jsboige' "
            "(GET /users/jsboige without a token answered 200)", err)
        self.assertEqual(
            [url for url, _headers, _timeout in requests],
            ["https://api.github.com/users/myia-po-2026", "https://api.github.com/users/jsboige"],
        )

    def test_no_shown_account_measured_the_refusal_says_so_and_names_none(self):
        rc, err, _requests = self._run(self.CLAIM, {self.LOGIN: "404", "jsboige": "404"})
        self.assertEqual(rc, 65)
        self.assertIn("none measured: GET /users/jsboige without a token did not answer 200", err)
        self.assertNotIn("e.g.", err)

    def test_a_shown_account_posts_with_no_warning_and_one_request(self):
        rc, err, requests = self._run(self.CLAIM, {self.LOGIN: "200"})
        self.assertEqual(rc, 0)
        self.poster.assert_called_once()
        self.assertEqual(err, "")
        self.assertEqual([url for url, _h, _t in requests], ["https://api.github.com/users/myia-po-2026"])

    def test_any_other_answer_posts_with_one_warning_line(self):
        rc, err, _requests = self._run(self.CLAIM, {self.LOGIN: "403"})
        self.assertEqual(rc, 0)
        self.poster.assert_called_once()
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("warning:", err)
        self.assertIn("GET /users/myia-po-2026 without a token answered '403')", err)

    def test_no_answer_posts_with_one_warning_line(self):
        rc, err, _requests = self._run(self.CLAIM, {self.LOGIN: None})
        self.assertEqual(rc, 0)
        self.poster.assert_called_once()
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("warning:", err)

    def test_an_unreadable_active_login_posts_with_one_warning_line_and_no_request(self):
        rc, err, requests = self._run(self.CLAIM, {self.LOGIN: "404"}, gh_code=1)
        self.assertEqual(rc, 0)
        self.poster.assert_called_once()
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("warning:", err)
        self.assertEqual(requests, [])

    def test_the_force_switch_posts_without_any_request(self):
        os.environ["GH_AS_ALLOW_HIDDEN"] = "1"
        rc, err, requests = self._run(self.CLAIM, {self.LOGIN: "404"})
        self.assertEqual(rc, 0)
        self.poster.assert_called_once()
        self.assertEqual(requests, [])
        self.assertEqual(err, "")

    def test_check_mode_never_asks(self):
        rc, _err, requests = self._run(
            ["5494", "--repo", DEFAULT_REPO, "--agent", "myia-po-2026"],
            {self.LOGIN: "404"},
        )
        self.assertEqual(rc, 0)
        self.assertEqual(requests, [])

    def test_a_blocked_claim_verdict_wins_over_the_guard(self):
        self.issue = {
            "number": 5494, "state": "OPEN",
            "comments": [comment("[CLAIMED] myia-po-2025 -- theirs", T0)],
        }
        # The foreign claim is one hour old: at the wall clock it would be stale,
        # and a stale claim warns instead of blocking.
        with patch("check_issue_claim.now_utc", return_value=T0 + timedelta(hours=1)):
            rc, _err, requests = self._run(self.CLAIM, {self.LOGIN: "404"})
        self.assertEqual(rc, 1)
        self.poster.assert_not_called()
        self.assertEqual(requests, [])

    def test_the_request_carries_no_token_and_is_bounded_in_time(self):
        _rc, _err, requests = self._run(self.CLAIM, {self.LOGIN: "200"})
        self.assertEqual(len(requests), 1)
        for _url, headers, timeout in requests:
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("Authorization".lower(), [name.lower() for name in headers])
            self.assertTrue(timeout and timeout > 0)

    def test_a_bot_login_is_asked_percent_encoded(self):
        rc, _err, requests = self._run(
            self.CLAIM, {"coursia-lane-po-2026[bot]": "404"}, login="coursia-lane-po-2026[bot]"
        )
        self.assertEqual(rc, 65)
        self.assertEqual(
            requests[0][0], "https://api.github.com/users/coursia-lane-po-2026%5Bbot%5D"
        )

    def test_gh_calls_of_a_refused_claim_are_reads_only(self):
        self._run(self.CLAIM, {self.LOGIN: "404"})
        self.assertEqual(self.gh_calls, [["api", "user", "--jq", ".login"]])


if __name__ == "__main__":
    unittest.main()
