#!/usr/bin/env python3
"""test_degraded_escalations_ring_bounded.py — la sonnerie tient en un seul message (#5041).

Le dashboard decoupe lui-meme tout `append` de plus de 4096 octets en
`[PART n/N]` (`dashboard.ts`, `MAX_INDIVIDUAL_MESSAGE_BYTES`). La sonnerie de
l'organe portait une ligne par escalade, rangees a part comprises : 11 parties
taggees `ASK-USER` pour 123 escalades (30/11), qui noyaient les vraies
questions du user sur `global`.

Decision user du 01/12 (option a, c.7312678946) : resume + escalades
reparables ; le range a part en compte par classe, sans ligne ; un seul
message sous le seuil ; la liste detaillee reste sur la sortie de l'organe ;
`publish_ring` signe de la lane qui sonne.

Deux contraintes que la taille ne doit pas casser, chacune temoignee ici :
  - la deduplication (#4896) relit les lanes dans le CORPS des sonneries ;
  - rien n'est jamais oublie au debord : ce qui ne tient pas est compte, et
    sonne au passage suivant.

Stdlib `unittest` seulement, sans G: ni reseau : `unittest discover -s
scripts/testing/python` tourne en CI sur ubuntu.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "diagnostic" / "check-degraded-escalations.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_degraded_escalations", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()
# Exactement 2 cycles apres un post de 01:00Z, derive du defaut de l'organe
# (meme convention que test_check_degraded_escalations.py, #5444).
NOW = (datetime(2026, 11, 3, 1, tzinfo=timezone.utc)
       + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS)
       ).strftime("%Y-%m-%dT%H:%M:%SZ")
# Tranche de reference des fixtures de deduplication (meme convention que
# test_check_degraded_escalations.py).
SLICE0 = 1750000000 // 86400 * 86400


def nbytes(text):
    """La grandeur que le dashboard decoupe : des OCTETS UTF-8, pas des caracteres."""
    return len(text.encode("utf-8"))


def escalation(lane, posted="2026-11-20T04:00:00Z", excerpt="mcp muet",
               known_defect=None, reader_defect=False, deadline=None):
    """Une escalade ECHUE, a la forme que rend `collect_escalations`."""
    if deadline is None:
        moment = (datetime.fromisoformat(posted.replace("Z", "+00:00"))
                  + timedelta(hours=cde.DEFAULT_CYCLES * cde.DEFAULT_CYCLE_HOURS))
        deadline = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"lane": lane, "posted": posted,
            "deadline": deadline,
            "status": "overdue", "excerpt": excerpt,
            "known_defect": known_defect, "reader_defect": reader_defect}


def seen_ring(body, at_epoch):
    """Une sonnerie deja lue, a la forme du store."""
    return {"ts": datetime.fromtimestamp(at_epoch, tz=timezone.utc),
            "lane": "any|ws", "tags": {cde.RING_TAG}, "body": body,
            "id": "degraded-escalation-abc123def456-1"}


def counted(body, label):
    """Le nombre porte par une ligne de debord (« ... et N <label> de plus »)."""
    match = re.search(r"\.\.\. et (\d+) " + label + r" de plus", body)
    return int(match.group(1)) if match else 0


def measured_lot():
    """La sonnerie lue le 30/11 14:10Z (corps de l'issue #5041) : 123 escalades
    echuees, dont 33 + 6 rangees a part, et 14 d'une seule lane."""
    rows = [escalation("myia-po-2028|CoursIA-2",
                       posted=f"2026-11-{15 + n // 5:02d}T{n % 24:02d}:24:39Z",
                       excerpt=f"Pile vLLM injoignable : modeles en 500 depuis {n} h")
            for n in range(14)]
    for n in range(70):  # 70 escalades sur 24 lanes
        rows.append(escalation(
            f"myia-po-202{1 + n % 6}|ws-{n % 24}",
            posted=f"2026-11-{20 + n % 9:02d}T{n % 24:02d}:00:00Z",
            excerpt=f"mcp muet sur {n} outils"))
    for n in range(33):
        rows.append(escalation(f"host-{n % 7}|ws", known_defect="#3345",
                               excerpt="worktree d'isolation refuse par le harnais"))
    for n in range(6):
        rows.append(escalation(f"reader-{n % 3}|ws", reader_defect=True,
                               excerpt="lecteur PG absent du processus"))
    return rows


# Le lot reel du 01/12 16:44Z, releve par po-2028 (sortie --json de l'organe) :
# (lane, escalades echuees, poste de la plus ancienne, son echeance). 123
# escalades reparables sur 26 lanes, instants a la microseconde comme le store
# les sert, plus 31 defauts d'hote et 6 pannes du lecteur.
LOT_0112 = [
    ("myia-ai-01|cluster-coordination", 1, "2026-11-14T23:20:18.109000Z", "2026-11-15T07:20:18.109000Z"),
    ("myia-po-2028|CoursIA-2", 53, "2026-11-15T02:42:47.569000Z", "2026-11-15T10:42:47.569000Z"),
    ("myia-po-2024|CoursIA-2", 2, "2026-11-17T05:52:43.469000Z", "2026-11-17T13:52:43.469000Z"),
    ("myia-po-2027|Maintenance", 2, "2026-11-18T12:09:54.846000Z", "2026-11-18T20:09:54.846000Z"),
    ("myia-po-2025|CoursIA-2", 9, "2026-11-18T21:16:40.988000Z", "2026-11-19T05:16:40.988000Z"),
    ("myia-po-2027|CoursIA", 6, "2026-11-19T02:27:03.632000Z", "2026-11-19T10:27:03.632000Z"),
    ("myia-ai-01|nanoclaw", 1, "2026-11-19T09:28:34.821000Z", "2026-11-19T17:28:34.821000Z"),
    ("myia-po-2024|CoursIA-3", 1, "2026-11-19T11:10:31.653000Z", "2026-11-19T19:10:31.653000Z"),
    ("myia-ai-01|Maintenance", 7, "2026-11-20T11:07:36.373000Z", "2026-11-20T19:07:36.373000Z"),
    ("myia-po-2024|CoursIA", 3, "2026-11-20T22:27:23.005000Z", "2026-11-21T06:27:23.005000Z"),
    ("myia-po-2025|Maintenance", 1, "2026-11-23T08:16:18.918000Z", "2026-11-23T16:16:18.918000Z"),
    ("myia-po-2023|roo-extensions", 1, "2026-11-23T21:15:21.128000Z", "2026-11-24T05:15:21.128000Z"),
    ("myia-po-2026|Maintenance", 1, "2026-11-24T10:06:35.705000Z", "2026-11-24T18:06:35.705000Z"),
    ("myia-ai-01|qdrant", 6, "2026-11-24T11:51:40.159000Z", "2026-11-24T19:51:40.159000Z"),
    ("myia-po-2027|claudish", 3, "2026-11-25T08:08:50.465000Z", "2026-11-25T16:08:50.465000Z"),
    ("myia-po-2026|roo-extensions", 5, "2026-11-25T16:12:43.698000Z", "2026-11-26T00:12:43.698000Z"),
    ("myia-po-2025|2026-MSMIS5IN11-Probas-ML", 1, "2026-11-25T18:26:56.751000Z", "2026-11-26T02:26:56.751000Z"),
    ("myia-po-2026|vllm", 3, "2026-11-26T15:23:15.256000Z", "2026-11-26T23:23:15.256000Z"),
    ("myia-po-2025|roo-extensions", 1, "2026-11-27T22:02:40.158000Z", "2026-11-28T06:02:40.158000Z"),
    ("myia-po-2026|claudish", 3, "2026-11-28T00:37:02.849000Z", "2026-11-28T08:37:02.849000Z"),
    ("myia-po-2025|CoursIA", 3, "2026-11-29T11:50:42.903000Z", "2026-11-29T19:50:42.903000Z"),
    ("myia-po-2023|CoursIA", 4, "2026-11-30T07:32:49.125000Z", "2026-11-30T15:32:49.125000Z"),
    ("myia-ai-01|vllm", 1, "2026-11-30T17:59:06.654000Z", "2026-12-01T01:59:06.654000Z"),
    ("myia-po-2025|2025-Epita-Intelligence-Symbolique", 1, "2026-12-01T00:19:19.294000Z", "2026-12-01T08:19:19.294000Z"),
    ("myia-po-2026|CoursIA-3", 1, "2026-12-01T00:51:58.008000Z", "2026-12-01T08:51:58.008000Z"),
    ("myia-po-2026|CoursIA-2", 3, "2026-12-01T03:19:03.415000Z", "2026-12-01T11:19:03.415000Z"),
]


def measured_lot_0112():
    """Le lot du 01/12 : 123 escalades reparables sur 26 lanes (53 sur une
    seule), 31 defauts d'hote connus, 6 pannes du lecteur."""
    rows = []
    for lane, count, posted, deadline in LOT_0112:
        moment = datetime.fromisoformat(posted.replace("Z", "+00:00"))
        for n in range(count):
            rows.append(escalation(
                lane, posted=moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                deadline=deadline,
                excerpt=f"{lane} — le store ne repond plus ({n} lectures "
                        f"muettes sur 3) ce cycle"))
            moment += timedelta(hours=7, minutes=n)
    rows.extend(escalation(f"host-{n % 7}|ws", known_defect="#3345",
                           excerpt="worktree d'isolation refuse par le harnais")
                for n in range(31))
    rows.extend(escalation(f"reader-{n % 3}|ws", reader_defect=True,
                           excerpt="lecteur PG absent du processus")
                for n in range(6))
    return rows


def legacy_body(rows):
    """Le corps d'AVANT #5041 (7adff2f7, `build_ring_content`) : une ligne par
    escalade, rangees a part comprises. Sert a prouver qu'un lot etait coupe."""
    lines = []
    for row in rows:
        if row.get("known_defect"):
            tag = f"[{row['known_defect']}] "
        elif row.get("reader_defect"):
            tag = "[lecteur] "
        else:
            tag = ""
        lines.append(f"- {row['lane']} — degrade depuis {row['posted']}, "
                     f"echeance {row['deadline']} depassee : "
                     f"{tag}{row['excerpt'][:120]}")
    return "\n".join(lines)


class RingBody(unittest.TestCase):
    """`build_ring_content` : la forme du message, et son plafond."""

    def test_the_threshold_is_the_dashboard_one(self):
        # dashboard.ts : `MAX_INDIVIDUAL_MESSAGE_BYTES = 4 * 1024`, et
        # `splitLargeMessage` ne coupe qu'AU-DELA.
        self.assertEqual(cde.RING_MAX_BYTES, 4 * 1024)

    def test_one_escalation_keeps_the_line_the_dedup_reads(self):
        # La forme d'une lane a UNE escalade est celle d'avant #5041, les
        # instants a la minute pres : les sonneries des deux formes se lisent
        # pareil, et la deduplication retrouve la lane.
        item = escalation("a|ws", posted="2026-11-03T00:00:00Z")
        body = cde.build_ring_content([item])
        # La ligne de sonnerie porte l'echeance a la minute pres.
        self.assertIn("\n- a|ws — degrade depuis 2026-11-03T00:00Z, "
                     f"echeance {item['deadline'][:16]}Z depassee : mcp muet\n",
                     body)
        self.assertTrue(body.startswith(
            "[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) d'environnement "
            "degrade non reparee(s) dans les delais, sur 1 lane(s).\n"), body)
        self.assertEqual(cde.ring_lanes_from_body(body), ["a|ws"])
        # Le detail n'est pas perdu : il reste sur la sortie de l'organe.
        self.assertIn("Liste complete, extrait par extrait : la sortie de "
                      "l'organe (pas ce message).", body)

    def test_many_escalations_on_one_lane_read_as_one_line(self):
        rows = [escalation("myia-po-2028|CoursIA-2",
                           posted=f"2026-11-{15 + n // 24:02d}T{n % 24:02d}:24:39Z",
                           excerpt=f"mcp muet {n}")
                for n in range(14)]
        rows.append(escalation("b|ws", posted="2026-11-25T10:00:00Z"))
        body = cde.build_ring_content(rows)
        self.assertEqual(cde.ring_lanes_from_body(body),
                         ["myia-po-2028|CoursIA-2", "b|ws"])
        # Une seule ligne : le compte, la plus ancienne, son extrait.
        self.assertIn("\n- myia-po-2028|CoursIA-2 — 14 escalade(s), la plus "
                     "ancienne degrade depuis 2026-11-15T00:24Z, echeance "
                     f"{rows[0]['deadline'][:16]}Z depassee : mcp muet 0\n", body)
        self.assertIn("15 escalade(s) d'environnement degrade non reparee(s) "
                      "dans les delais, sur 2 lane(s).", body)
        self.assertNotIn("mcp muet 1", body)

    def test_the_lot_measured_on_30_nov_now_fits_in_one_message(self):
        rows = measured_lot()
        # Témoin du lot : sous l'ancienne forme, le dashboard le coupait.
        self.assertGreater(nbytes(legacy_body(rows)), cde.RING_MAX_BYTES)
        body = cde.build_ring_content(rows)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        # Les 25 lanes reparables sont toutes nommees, et le budget restant
        # sert des extraits.
        self.assertEqual(set(cde.ring_lanes_from_body(body)),
                         {row["lane"] for row in rows
                          if not row["known_defect"] and not row["reader_defect"]})
        self.assertGreater(len(cde.ring_lanes_from_body(body)), 0)
        self.assertRegex(body, r"(?m)^- myia-po-2028\|CoursIA-2 — .* depassee : ")
        self.assertNotIn("non listee(s)", body)
        # Le range a part : 39 escalades pesent leurs deux comptes.
        self.assertTrue(body.startswith(
            "[ASK-USER][DEGRADED-ESCALATION] 84 escalade(s) d'environnement "
            "degrade non reparee(s) dans les delais, sur 25 lane(s) ; 33 "
            "autre(s) rangee(s) a part : defaut connu de l'hote (#3345 x33), "
            "qu'aucune lane ne peut reparer ; 6 rangee(s) a part : panne du "
            "lecteur de l'organe (exit 1), remede siege : variable "
            "ORGAN_ENV_FILE (chemin) ou --env-file.\n"), body.split("\n")[0])

    def test_the_lot_measured_on_01_dec_names_every_repairable_lane(self):
        # 26 lanes reparables, une de plus que la veille. Mesure sur ce lot
        # avant le passage a la minute : 3 997 octets, 23 lanes nommees et
        # une ligne de debord pour les trois dernieres.
        rows = measured_lot_0112()
        self.assertGreater(nbytes(legacy_body(rows)), cde.RING_MAX_BYTES)
        body = cde.build_ring_content(rows)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        self.assertEqual(set(cde.ring_lanes_from_body(body)),
                         {lane for lane, _c, _p, _d in LOT_0112})
        self.assertEqual(len(cde.ring_lanes_from_body(body)), 26)
        self.assertNotIn("non listee(s)", body)
        self.assertIn("\n- myia-po-2028|CoursIA-2 — 53 escalade(s), la plus "
                     "ancienne degrade depuis 2026-11-15T02:42Z, echeance "
                     "2026-11-15T10:42Z depassee", body)
        self.assertTrue(body.startswith(
            "[ASK-USER][DEGRADED-ESCALATION] 123 escalade(s) d'environnement "
            "degrade non reparee(s) dans les delais, sur 26 lane(s) ; 31 "
            "autre(s) rangee(s) a part : defaut connu de l'hote (#3345 x31), "),
            body.split("\n")[0])
        # Vingt lanes deja sonnees dans la tranche (#4896) : elles passent en
        # fin de liste, et le message tient encore sans debord.
        rung = {lane for lane, _c, _p, _d in LOT_0112[:20]}
        again = cde.build_ring_content(rows, rung_lanes=rung)
        self.assertLessEqual(nbytes(again), cde.RING_MAX_BYTES)
        self.assertNotIn("non listee(s)", again)
        self.assertEqual(set(cde.ring_lanes_from_body(again)),
                         {lane for lane, _c, _p, _d in LOT_0112})

    def test_ring_minute_drops_what_the_reader_does_not_use(self):
        # Dix octets par date : ce qui met les 26 lanes sous le seuil.
        self.assertEqual(cde._ring_minute("2026-11-15T02:42:47.569000Z"),
                         "2026-11-15T02:42Z")
        self.assertEqual(cde._ring_minute("2026-11-03T00:00:00Z"),
                         "2026-11-03T00:00Z")

    def test_ring_minute_invents_neither_zone_nor_text(self):
        # Le fuseau ecrit est garde ; un instant sans fuseau reste sans
        # fuseau (jamais de `Z` ajoute a une heure locale) ; tout ce qui
        # n'est pas un instant ISO reste tel quel.
        self.assertEqual(cde._ring_minute("2026-11-15T02:42:47+02:00"),
                         "2026-11-15T02:42+02:00")
        self.assertEqual(cde._ring_minute("2026-11-15T02:42:47"),
                         "2026-11-15T02:42")
        for text in ("inconnu", "", "2026-11-15", "2026-11-15T02:42Z texte"):
            self.assertEqual(cde._ring_minute(text), text)

    def test_apart_escalations_are_counts_per_class_without_lines(self):
        host = [escalation(f"host-{n % 5}|ws", known_defect="#3345", excerpt=f"h{n}")
                for n in range(33)]
        host += [escalation("host-other|ws", known_defect="#9999", excerpt="autre defaut")
                 for _ in range(2)]
        reader = [escalation(f"reader-{n % 3}|ws", reader_defect=True, excerpt=f"lecteur {n}")
                  for n in range(6)]
        repairable = [escalation("r1|ws"), escalation("r2|ws", posted="2026-11-21T04:00:00Z")]
        body = cde.build_ring_content(repairable + host + reader)
        self.assertEqual(cde.ring_lanes_from_body(body), ["r1|ws", "r2|ws"])
        self.assertIn("; 35 autre(s) rangee(s) a part : defaut connu de l'hote "
                      "(#3345 x33, #9999 x2), qu'aucune lane ne peut reparer ; "
                      "6 rangee(s) a part : panne du lecteur de l'organe "
                      "(exit 1), remede siege : variable ORGAN_ENV_FILE "
                      "(chemin) ou --env-file.", body)
        for text in ("host-0|ws", "host-4|ws", "host-other|ws", "reader-0|ws",
                     "reader-2|ws", "h0", "h17", "autre defaut", "lecteur 3"):
            self.assertNotIn(text, body, text)

    def test_apart_summary_is_deduplicated_without_exposing_lanes(self):
        # Le resume se reconnait a son en-tete, sans publier les lanes
        # rangees a part.
        apart = ([escalation(f"host-{n}|ws", known_defect="#3345") for n in range(3)]
                 + [escalation(f"reader-{n}|ws", reader_defect=True) for n in range(2)])
        body = cde.build_ring_content(apart)
        self.assertTrue(body.startswith(
            "[ASK-USER][DEGRADED-ESCALATION] aucune panne reparable en retard ; "
            "5 escalade(s) rangee(s) a part (3 defaut connu de l'hote : #3345 "
            "x3, 2 panne du lecteur) ; remede siege du lecteur : variable "
            "ORGAN_ENV_FILE (chemin) ou --env-file.\n"), body)
        self.assertEqual(cde.ring_lanes_from_body(body), [])
        for row in apart:
            self.assertNotIn(row["lane"], body)
        # Aller-retour : cette sonnerie vue dans la tranche eteint le lot.
        seen = seen_ring(body, SLICE0 + 1800)
        self.assertIsNone(cde.build_ring_id(
            apart, now=SLICE0 + 3600, seen_ring_entries=[seen]))
        # Contre-temoin : une sonnerie vue qui ne nomme aucune de ces lanes
        # n'eteint rien.
        other = seen_ring("- elsewhere|ws — degrade depuis 2026-11-03T00:00:00Z",
                          SLICE0 + 1800)
        self.assertIsNotNone(cde.build_ring_id(
            apart, now=SLICE0 + 3600, seen_ring_entries=[other]))

    def test_apart_summary_slice_and_partial_views(self):
        first = [escalation("host-a|ws", known_defect="#3345")]
        second = [escalation("host-b|ws", known_defect="#3345")]
        now = SLICE0 + 3600
        first_id = cde.build_ring_id(first, now=now, seen_ring_entries=[])
        self.assertEqual(first_id, cde.build_ring_id(second, now=now, seen_ring_entries=[]))
        seen = seen_ring(cde.build_ring_content(first), now)
        self.assertIsNone(cde.build_ring_id(second, now=now + 1, seen_ring_entries=[seen]))
        self.assertIsNotNone(cde.build_ring_id(second, now=SLICE0 + 86401, seen_ring_entries=[seen]))
        # Un resume ne masque pas une panne reparable, meme sur son auteur.
        repairable = [escalation("any|ws")]
        self.assertIsNotNone(cde.build_ring_id(repairable, now=now + 1, seen_ring_entries=[seen]))

    def test_a_lane_rung_for_a_repairable_fault_does_not_mute_the_set_aside_summary(self):
        # Revue ai-01 du 02/12 sur #5069 : une lane sonnee plus tot dans la
        # tranche pour une panne REPARABLE (depuis reparee) garde une escalade
        # rangee a part. Aucun resume n'a ete poste dans la tranche ; le
        # filtre par lane vidait pourtant le lot, qui ne sonnait plus.
        apart = [escalation("myia-po-2027|roo-extensions", known_defect="#3345")]
        now = SLICE0 + 3600
        earlier = seen_ring(
            "- myia-po-2027|roo-extensions — degrade depuis 2026-11-02T22:00:00Z, "
            "echeance 2026-11-03T06:00:00Z depassee : autre panne", SLICE0 + 600)
        self.assertEqual(cde.ring_lanes_already_posted([earlier], now=now),
                         {"myia-po-2027|roo-extensions"})
        self.assertFalse(cde.summary_ring_already_posted([earlier], now))
        # Toute lane du lot est deja sonnee, et le lot sonne quand meme : c'est
        # l'id d'un lot sans sonnerie vue.
        self.assertEqual(cde.build_ring_id(apart, now=now, seen_ring_entries=[earlier]),
                         cde.build_ring_id(apart, now=now, seen_ring_entries=[]))
        # Le resume poste dans la tranche eteint le lot -- lui seul.
        summary = seen_ring(cde.build_ring_content(apart), SLICE0 + 1200)
        self.assertIsNone(cde.build_ring_id(
            apart, now=now, seen_ring_entries=[earlier, summary]))
        self.assertIsNotNone(cde.build_ring_id(
            apart, now=SLICE0 + 86400 + 3600, seen_ring_entries=[earlier, summary]))

    def test_mirror_summary_and_legacy_mixed_ring(self):
        apart = [escalation("host|ws", known_defect="#3345")]
        body = cde.build_ring_content(apart)
        seen = seen_ring("[msg: degraded-escalation-abc-1]\n[tags: ASK-USER, DEGRADED-ESCALATION]\n\n" + body, SLICE0 + 1)
        self.assertIsNone(cde.build_ring_id(apart, now=SLICE0 + 2, seen_ring_entries=[seen]))
        self.assertIsNotNone(cde.build_ring_id([escalation("any|ws")], now=SLICE0 + 2, seen_ring_entries=[seen]))
        legacy = seen_ring("- repair|ws — panne\nRangees a part -- defaut connu :\n- host|ws — ancien defaut", SLICE0 + 1)
        self.assertEqual(cde.ring_lanes_already_posted([legacy], now=SLICE0 + 2), {"repair|ws"})
        self.assertIsNotNone(cde.build_ring_id([escalation("host|ws")], now=SLICE0 + 2, seen_ring_entries=[legacy]))
        future = seen_ring("- future|ws — panne", SLICE0 + 86401)
        self.assertEqual(cde.ring_lanes_already_posted([future], now=SLICE0 + 2), set())

    def test_a_lane_too_long_to_name_is_counted_never_dropped(self):
        # Entree extreme : le nom seul depasse le budget. Aucune ligne ne
        # tient, mais la lane est COMPTEE -- rien ne disparait en silence, et
        # le message reste sous le seuil.
        rows = [escalation("short|ws"), escalation("L" * 5000 + "|ws")]
        body = cde.build_ring_content(rows)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        self.assertEqual(cde.ring_lanes_from_body(body), ["short|ws"])
        self.assertEqual(counted(body, r"lane\(s\)"), 1)
        alone = cde.build_ring_content(rows[1:], rung_lanes={"short|ws"})
        self.assertLessEqual(nbytes(alone), cde.RING_MAX_BYTES)
        self.assertEqual(counted(alone, r"lane\(s\)"), 1)

    def test_every_lane_is_named_before_any_excerpt(self):
        rows = [escalation(f"lane-{n:02d}|ws", posted=f"2026-11-{10 + n:02d}T04:00:00Z",
                           excerpt=f"panne {n:02d} " + "x" * 40)
                for n in range(10)]
        everything = cde.build_ring_content(rows, max_bytes=10 ** 6)
        detailed = [cde.ring_lane_line(row["lane"], 1, row) for row in rows]
        compact = [cde.ring_lane_line(row["lane"], 1, row, detailed=False)
                   for row in rows]
        # Le corps tout compact : le corps tout detaille, ou chaque ligne a
        # perdu son extrait.
        all_compact = (nbytes(everything)
                       - sum(nbytes(line) + 1 for line in detailed)
                       + sum(nbytes(line) + 1 for line in compact))
        # Budget exact pour les 10 lignes compactes + UN extrait.
        budget = all_compact + nbytes(detailed[0]) - nbytes(compact[0])
        body = cde.build_ring_content(rows, max_bytes=budget)
        self.assertEqual(nbytes(body), budget)
        self.assertEqual(cde.ring_lanes_from_body(body),
                         [row["lane"] for row in rows])
        with_excerpt = [line for line in body.split("\n")
                        if line.startswith("- ") and " : " in line]
        self.assertEqual(len(with_excerpt), 1, with_excerpt)
        # L'extrait va a l'escalade la plus ancienne.
        self.assertTrue(with_excerpt[0].startswith("- lane-00|ws "), with_excerpt)

    def test_overflow_is_counted_and_rings_again_at_the_next_pass(self):
        rows = [escalation(f"lane-{n:03d}|ws",
                           posted=f"2026-11-{1 + n % 28:02d}T{n % 24:02d}:00:00Z",
                           excerpt="mcp muet " + "x" * 100)
                for n in range(80)]
        body = cde.build_ring_content(rows)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        named = cde.ring_lanes_from_body(body)
        self.assertTrue(0 < len(named) < len(rows), (len(named), len(rows)))
        self.assertEqual(len(named) + counted(body, r"lane\(s\)"), len(rows))
        self.assertIn("non listee(s)", body)
        # Une lane non listee n'est dans aucune sonnerie : elle n'est pas
        # eteinte, le lot sonne encore.
        self.assertIsNotNone(cde.build_ring_id(
            rows, now=SLICE0 + 3600,
            seen_ring_entries=[seen_ring(body, SLICE0 + 1800)]))
        # Au passage suivant les lanes deja sonnees passent APRES : ce sont
        # elles qui tombent au debord, jamais une lane qui n'a pas sonne.
        rung = set(named)
        body2 = cde.build_ring_content(rows, rung_lanes=rung)
        named2 = cde.ring_lanes_from_body(body2)
        fresh = [lane for lane in named2 if lane not in rung]
        self.assertTrue(fresh)
        self.assertEqual(named2[:len(fresh)], fresh)
        # Finalement tout le lot est nomme, en un nombre borne de messages
        # qui tiennent chacun sous le seuil.
        rung = set()
        for _ in range(8):
            body = cde.build_ring_content(rows, rung_lanes=rung)
            self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
            fresh = [lane for lane in cde.ring_lanes_from_body(body)
                     if lane not in rung]
            self.assertTrue(fresh, "un passage sans lane nouvelle bouclerait")
            rung.update(fresh)
            if len(rung) == len(rows):
                break
        self.assertEqual(len(rung), len(rows))

    def test_notices_travel_first_verbatim_and_are_counted_at_overflow(self):
        rows = [escalation("a|ws"), escalation("b|ws", posted="2026-11-21T04:00:00Z")]
        notices = [
            f"lane-{n:02d}|ws postee 2026-11-0{1 + n % 9}T00:00:00Z (overdue) : "
            f"derniere copie lisible = archive workspace-ws-2026-11-0{1 + n % 9}"
            f"T10-00-00.md — sort de la fenetre de lecture a 2026-12-0{1 + n % 9}"
            f"T10:00:00Z (dans {3.5 - n * 0.1:.1f} h) ; sans re-post, l'organe "
            f"ne la lira plus"
            for n in range(25)]
        body = cde.build_ring_content(rows, window_notices=notices)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        lines = body.split("\n")
        notice_lines = [line for line in lines if line.startswith("- lane-")]
        self.assertTrue(0 < len(notice_lines) < len(notices), len(notice_lines))
        # Mot pour mot, dans l'ordre donne (du plus proche de sortir au plus
        # lointain) ; le reste est compte.
        self.assertEqual(notice_lines, ["- " + text for text in notices[:len(notice_lines)]])
        self.assertEqual(len(notice_lines) + counted(body, r"avis de sortie de fenetre"),
                         len(notices))
        # L'avis ne reviendra pas, l'escalade due si : il part avant.
        first_lane = min(index for index, line in enumerate(lines)
                         if line.startswith("- a|ws — ") or line.startswith("- b|ws — "))
        self.assertLess(lines.index(notice_lines[0]), first_lane)

    def test_size_is_counted_in_bytes_not_in_characters(self):
        rows = [escalation("a|ws", excerpt="é" * 120)]
        with_excerpt = cde.build_ring_content(rows, max_bytes=10 ** 6)
        compact = cde.build_ring_content(rows, max_bytes=nbytes(with_excerpt) - 1)
        # L'extrait : 123 caracteres de plus, 243 octets de plus.
        self.assertEqual(len(with_excerpt) - len(compact), 123)
        self.assertEqual(nbytes(with_excerpt) - nbytes(compact), 243)
        # Un budget qui suffit en caracteres et non en octets : pas d'extrait.
        budget = nbytes(compact) + 123
        self.assertLessEqual(len(with_excerpt), budget)
        self.assertGreater(nbytes(with_excerpt), budget)
        body = cde.build_ring_content(rows, max_bytes=budget)
        self.assertEqual([line for line in body.split("\n")
                          if line.startswith("- ") and " : " in line], [], body)
        self.assertLessEqual(nbytes(body), budget)

    def test_a_saturated_lot_still_pays_the_rung_by_footer(self):
        # Le pied « Sonnee par … » est reserve dans le budget (sans lui, les
        # tests de saturation meurent) ; ce test le fige sur un lot SATURE,
        # seul cas ou il coute des lanes : le plafond tient, le pied est la,
        # et la lane qu'il nomme n'est jamais lue comme lane du lot (#4896).
        rows = [escalation(f"lane-{n:03d}|ws", excerpt="e" * 200)
                for n in range(120)]
        author = {"machineId": "myia-web2", "workspace": "roo-extensions"}
        footer = cde.ring_rung_by_line(author)
        without = cde.build_ring_content(rows)
        with_rung = cde.build_ring_content(rows, rung_by=author)
        self.assertLessEqual(nbytes(without), cde.RING_MAX_BYTES)
        self.assertLessEqual(nbytes(with_rung), cde.RING_MAX_BYTES)
        self.assertNotIn(footer, without)
        self.assertIn(footer, with_rung)
        self.assertNotIn("myia-web2:roo-extensions",
                         cde.ring_lanes_from_body(with_rung))
        # Le prix du pied, mesure sur ce lot : une a deux lanes listees de
        # moins (elles passent sur la ligne de debord et resonnent au passage
        # suivant). Ce n'est pas une perte : la dette reste comptee.
        named_without = len(cde.ring_lanes_from_body(without))
        named_with = len(cde.ring_lanes_from_body(with_rung))
        self.assertGreater(named_without, 0)
        self.assertGreaterEqual(named_with, named_without - 2)

    def test_no_declaration_token_on_the_new_paths(self):
        # Un `[REPAIRED]` litteral dans la sonnerie serait lu comme la
        # reparation de l'escalade qu'elle sonne.
        rows = [escalation(f"l{n}|ws", excerpt="vu `[DEGRADED]` puis `[REPAIRED]`")
                for n in range(60)]
        apart = [escalation("host|ws", known_defect="#3345",
                            excerpt="post `[REPAIRED]` en prose"),
                 escalation("reader|ws", reader_defect=True,
                            excerpt="`[DONE]` ne ferme rien")]
        bodies = (cde.build_ring_content(rows),
                  cde.build_ring_content(apart),
                  cde.build_ring_content(apart, window_notices=[
                      "x|ws postee t : `[REPAIRED]` litteral — sortie a t+8h"]))
        for body in bodies:
            self.assertIsNone(cde.DECLARATION_TOKEN_RE.search(body), body)

    def test_many_notices_leave_room_for_repairable_lanes(self):
        rows = [escalation("a|ws"), escalation("b|ws")]
        notices = [f"notice-{n} " + "x" * 220 for n in range(100)]
        body = cde.build_ring_content(rows, window_notices=notices)
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)
        self.assertEqual(set(cde.ring_lanes_from_body(body)), {"a|ws", "b|ws"})
        self.assertIn("avis de sortie de fenetre de plus", body)

    def test_an_excerpt_stays_on_its_own_lane_when_an_earlier_lane_is_dropped(self):
        # L'appariage ligne compacte / ligne detaillee se fait par lane : une
        # lane ecartee ne doit pas laisser son extrait prendre la place de la
        # suivante.
        emitted, dropped = cde._ring_fit_lines(
            [], [("x" * 50, "X"), ("b", "b : detail")], [], 11)
        self.assertEqual((emitted, dropped), (["b : detail"], 1))


class PublishRingAuthor(unittest.TestCase):
    """`publish_ring` signe de la lane qui sonne."""

    def setUp(self):
        self.calls = []

        def transport(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            self.calls.append((arguments, url, bearer, client))
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        patcher = mock.patch.object(cde, "_load_transport", return_value=transport)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_calling_lane_is_the_author(self):
        # Mesure ai-01 01/12 : 355 des 363 sonneries d'un mois portaient
        # `myia-ai-01|roo-extensions` -- l'hote qui servait l'appel, pas la
        # lane qui sonnait. Le recensement ne pouvait pas dire qui sonne.
        author = {"machineId": "myia-po-2028", "workspace": "roo-extensions"}
        outcome = cde.publish_ring([escalation("a|ws")], "https://example.invalid",
                                   "test-bearer", author=author)
        self.assertEqual(outcome, "posted")
        arguments, url, bearer, client = self.calls[0]
        self.assertEqual(arguments["author"], author)
        self.assertEqual((arguments["action"], arguments["type"], arguments["tags"]),
                         ("append", "global", ["ASK-USER", "DEGRADED-ESCALATION"]))
        self.assertEqual((url, bearer, client),
                         ("https://example.invalid", "test-bearer",
                          "degraded-escalations"))
        self.assertLessEqual(nbytes(arguments["content"]), cde.RING_MAX_BYTES)

    def test_without_an_author_there_is_no_field(self):
        cde.publish_ring([escalation("a|ws")], "https://example.invalid", "test-bearer")
        self.assertNotIn("author", self.calls[0][0])

    # --- #5041 (suite) : un auteur refuse ne tait pas la sonnerie ----------
    # Texte mesure le 04/12 en refusant `myia-web2` sur le chemin reel de la
    # sonnerie (`assertStampsMachine`, message-helpers.ts, #4135).
    REFUSAL = ('Paramètre "author" refusé : la machine « myia-web2 » n\'est pas '
               'assertable sur ce process (ROOSYNC_TRUSTED_CALLER_IDS ne la '
               'liste pas).')

    def _patch_transport(self, transport):
        patcher = mock.patch.object(cde, "_load_transport",
                                    return_value=transport)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_refused_author_falls_back_once_without_the_stamp(self):
        author = {"machineId": "myia-web2", "workspace": "roo-extensions"}
        seen = []

        def transport(arguments, url, bearer, timeout=10.0, client=None,
                      return_rejected_text=False, **_kw):
            seen.append((dict(arguments), return_rejected_text))
            if "author" in arguments:
                # Comme le transport reel : le texte n'est rendu que sur
                # demande explicite (`return_rejected_text`).
                return self.REFUSAL if return_rejected_text else None
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        self._patch_transport(transport)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            outcome = cde.publish_ring([escalation("a|ws")],
                                       "https://example.invalid", "test-bearer",
                                       author=author)
        self.assertEqual(outcome, "posted")
        self.assertEqual(len(seen), 2, [a.get("author") for a, _ in seen])
        first, first_flag = seen[0]
        second, second_flag = seen[1]
        self.assertEqual(first["author"], author)
        self.assertTrue(first_flag)
        self.assertNotIn("author", second)
        self.assertTrue(second_flag)
        # Le refus n'a rien ecrit : meme id d'idempotence, donc pas de doublon.
        self.assertEqual(second["messageId"], first["messageId"])
        # Le corps garde QUI sonne, et nomme le remede operateur.
        self.assertIn("Sonnee par myia-web2:roo-extensions", second["content"])
        self.assertIn("ROOSYNC_TRUSTED_CALLER_IDS", second["content"])
        self.assertIn("`myia-web2`", second["content"])
        self.assertLessEqual(nbytes(second["content"]), cde.RING_MAX_BYTES)
        self.assertIn("repli SANS `author`", stderr.getvalue())

    def test_any_other_server_rejection_stays_a_failure(self):
        author = {"machineId": "myia-web2", "workspace": "roo-extensions"}
        seen = []

        def transport(arguments, url, bearer, timeout=10.0, client=None,
                      return_rejected_text=False, **_kw):
            seen.append(arguments)
            return "Error: something else entirely (EACCES)"

        self._patch_transport(transport)
        with contextlib.redirect_stderr(io.StringIO()):
            outcome = cde.publish_ring([escalation("a|ws")],
                                       "https://example.invalid", "test-bearer",
                                       author=author)
        self.assertIsNone(outcome)
        self.assertEqual(len(seen), 1)  # aucun repli sur un autre refus

    def test_a_fallback_that_is_also_refused_is_a_failure(self):
        author = {"machineId": "myia-web2", "workspace": "roo-extensions"}

        def transport(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            return self.REFUSAL

        self._patch_transport(transport)
        with contextlib.redirect_stderr(io.StringIO()):
            outcome = cde.publish_ring([escalation("a|ws")],
                                       "https://example.invalid", "test-bearer",
                                       author=author)
        self.assertIsNone(outcome)

    def test_the_as_refusal_is_not_the_author_refusal(self):
        # `as` est un autre parametre, un autre chemin (message-helpers.ts) :
        # le repli ne doit pas s'y declencher.
        self.assertFalse(cde.author_stamp_refused(
            'Paramètre "as" refusé : l\'identité « myia-web2 » n\'est pas '
            'assertable sur ce process'))
        self.assertFalse(cde.author_stamp_refused("Error: something else"))
        self.assertFalse(cde.author_stamp_refused(None))

    def test_the_rung_by_line_is_not_a_lane_of_the_lot(self):
        # La deduplication #4896 relit `- <lane> — ` : la ligne d'attribution
        # ne doit jamais etre prise pour une lane sonnee du lot.
        body = cde.build_ring_content(
            [escalation("a|ws")],
            rung_by={"machineId": "myia-web2", "workspace": "roo-extensions"})
        self.assertIn("Sonnee par myia-web2:roo-extensions", body)
        self.assertNotIn("myia-web2:roo-extensions", cde.ring_lanes_from_body(body))
        self.assertLessEqual(nbytes(body), cde.RING_MAX_BYTES)


class _GitSeat(unittest.TestCase):
    """Un depot git jetable nomme `ws-demo` : jamais la config ni l'identite
    du siege, et la machine posee par l'environnement."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Jamais la config git du siege : ni signature, ni hook, ni identite.
        self.empty_config = self.root / "gitconfig-empty"
        self.empty_config.write_text("", encoding="utf-8")
        patcher = mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2028",
                                               "HOSTNAME": "MYIA-PO-2028"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *arguments, cwd):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=str(self.empty_config),
                   GIT_CONFIG_SYSTEM=str(self.empty_config))
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "-c", "user.name=t",
             "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
             *arguments],
            cwd=cwd, check=True, capture_output=True, env=env)

    def repository(self):
        main = self.root / "ws-demo"
        main.mkdir()
        (main / "f.txt").write_text("x", encoding="utf-8")
        self.git("init", cwd=main)
        self.git("add", "f.txt", cwd=main)
        self.git("commit", "-m", "init", cwd=main)
        return main


class RingAuthor(_GitSeat):
    """#5232 seat-pass — l'auteur de la sonnerie vient d'un ARGUMENT EXPLICITE
    (`--author`, sinon `--lane`), jamais du repertoire courant."""

    def test_explicit_author_is_parsed(self):
        self.assertEqual(cde.parse_ring_author("myia-po-2028:roo-extensions"),
                         {"machineId": "myia-po-2028",
                          "workspace": "roo-extensions"})
        self.assertEqual(cde.parse_ring_author("MYIA-PO-2028 | CoursIA"),
                         {"machineId": "myia-po-2028", "workspace": "CoursIA"})
        self.assertEqual(cde.ring_author("a:ws"),
                         {"machineId": "a", "workspace": "ws"})
        # --author l'emporte sur --lane ; sans --author, la lane filtree signe.
        self.assertEqual(cde.ring_author("a:ws", "b:ws2"),
                         {"machineId": "a", "workspace": "ws"})
        self.assertEqual(cde.ring_author(None, "b:ws2"),
                         {"machineId": "b", "workspace": "ws2"})
        for bad in ("", "   ", "no-colon", ":ws", "machine:", "|ws", "machine|"):
            self.assertIsNone(cde.parse_ring_author(bad), repr(bad))

    def test_no_explicit_argument_gives_no_author_even_inside_a_repository(self):
        # Temoin de l'ancien defaut : le cwd est un depot git nomme ws-demo —
        # l'organe ne le lit plus. Sans argument, pas d'auteur.
        main = self.repository()
        previous = os.getcwd()
        os.chdir(main)
        self.addCleanup(os.chdir, previous)
        self.assertIsNone(cde.ring_author())
        self.assertIsNone(cde.ring_author(None, None))


class MainSignsTheRing(_GitSeat):
    """`main() --ring` : la sonnerie est signee, ou l'organe le DIT."""

    def setUp(self):
        super().setUp()
        # Un test ne lit JAMAIS la config reelle du siege (meme neutralisation
        # que test_check_degraded_escalations.py).
        for patcher in (mock.patch.object(cde, "read_hkcu_env_pointer", return_value=None),
                        mock.patch.object(cde, "ORGAN_ENV_FILE",
                                          self.root / "no-seat-default.env")):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(cde.ORGAN_ENV_POINTER, None)

    def ring_main(self, cwd, *extra):
        dashboard = Path(cwd) / "escalation.md"
        dashboard.write_text(
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n",
            encoding="utf-8")
        calls = []

        def transport(arguments, url, bearer, timeout=10.0, client=None, **_kw):
            calls.append(arguments)
            return {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "action": "append"})}]}

        previous = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, previous)
        err = io.StringIO()
        with mock.patch.object(cde, "_load_transport", return_value=transport), \
                contextlib.redirect_stderr(err):
            code = cde.main(["--dashboard-file", str(dashboard), "--now", NOW,
                             "--ring", "--ring-bearer", "test-bearer",
                             "--env-file", "", *extra])
        return code, calls, err.getvalue()

    def test_the_ring_is_signed_with_the_explicit_author(self):
        # #5232 seat-pass : l'auteur se donne en argument ; le cwd est un depot
        # git (ws-demo) et n'est PAS lu — c'est l'argument qui signe.
        code, calls, err = self.ring_main(
            self.repository(), "--author", "myia-po-2028:roo-extensions")
        self.assertEqual(code, 2, err)
        self.assertEqual(calls[0]["author"],
                         {"machineId": "myia-po-2028",
                          "workspace": "roo-extensions"})
        self.assertNotIn("auteur de la sonnerie non resolu", err)

    def test_without_explicit_author_the_cwd_is_not_read(self):
        # Meme cwd = depot git ws-demo : sans argument, aucun auteur n'est
        # invente — pas de champ, WARNING qui nomme le remede.
        code, calls, err = self.ring_main(self.repository())
        self.assertEqual(code, 2, err)
        self.assertNotIn("author", calls[0])
        self.assertIn("auteur de la sonnerie non resolu", err)
        self.assertIn("--author machine:workspace", err)

    def test_an_invalid_explicit_author_refuses_the_pass(self):
        code, calls, err = self.ring_main(self.repository(), "--author", "pas-une-lane")
        self.assertEqual(code, 1)
        self.assertEqual(calls, [])
        self.assertIn("--author invalide", err)


class OrganStdoutKeepsTheDetail(unittest.TestCase):
    """Le detail reste sur la sortie de l'organe : une ligne par escalade."""

    def test_stdout_lists_what_the_ring_no_longer_carries(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        dashboard = Path(root.name) / "escalations.md"
        dashboard.write_text(
            "### [2026-11-03T00:00:00.000Z] a|ws\n\n[DEGRADED] mcp muet\n\n"
            "### [2026-11-03T00:00:00.000Z] b|ws\n\n"
            "[DEGRADED] Isolation sous-agent : worktree refuse par le harnais, #3345\n\n"
            "### [2026-11-03T00:00:00.000Z] c|ws\n\n"
            "[DEGRADED] Instrument check-degraded-escalations.py : rc=1, lecteur PG absent\n",
            encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cde.main(["--dashboard-file", str(dashboard), "--now", NOW,
                             "--env-file", ""])
        self.assertEqual(code, 2, err.getvalue())
        stdout = out.getvalue()
        for text in ("a|ws", "b|ws", "c|ws", "mcp muet", "worktree refuse par le harnais",
                     "lecteur PG absent"):
            self.assertIn(text, stdout, text)
        # Les deux rangees a part y sont, marquees comme telles.
        self.assertEqual(stdout.count("A-PART"), 2, stdout)
        self.assertIn("[defaut connu de l'hote #3345]", stdout)


if __name__ == "__main__":
    unittest.main()
