#!/usr/bin/env python3
"""test_degraded_escalations_inline_5874.py - portee lue juste derriere le
jeton `[REPAIRED]` (#5874).

Stdlib `unittest` : la CI lance `unittest discover -s scripts/testing/python`,
qui ne collecte pas des fonctions de test isolees.
"""

import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "diagnostic"
          / "check-degraded-escalations.py")


def _load():
    spec = importlib.util.spec_from_file_location("degraded_5874", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cde = _load()


def at(day, hour, minute):
    return datetime(2026, 11, day, hour, minute, tzinfo=timezone.utc)


class InlineScope(unittest.TestCase):

    def test_inline_scope_closes_only_named_escalation(self):
        repair = {"body": "[REPAIRED] scope: #32245"}
        first = {"body": "[DEGRADED] #31574", "ts": at(2, 23, 25)}
        second = {"body": "[DEGRADED] #32245", "ts": at(3, 0, 13)}
        self.assertFalse(cde.repair_closes(repair, first))
        self.assertTrue(cde.repair_closes(repair, second))

    def test_the_whole_end_of_the_line_is_read(self):
        # Dit dans la doc : une issue citee derriere la premiere est nommee.
        repair = {"body": "[REPAIRED] scope: #32245 (cf. aussi #31574)"}
        self.assertEqual(cde.repair_scope(repair)[0], {"#32245", "#31574"})

    def test_dedicated_line_takes_priority(self):
        repair = {"body": "[REPAIRED] scope: #32245\nscope: #31574"}
        self.assertEqual(cde.repair_scope(repair)[0], {"#31574"})

    def test_blank_dedicated_scope_does_not_read_following_line(self):
        for newline in ("\n", "\r\n"):
            for blank in ("", "  \t"):
                with self.subTest(newline=repr(newline), blank=repr(blank)):
                    body = newline.join(("[REPAIRED]", f"scope:{blank}",
                                         "mesure a 11:00Z : ok"))
                    repair = {"body": body}
                    self.assertFalse(cde.repair_scope(repair)[2])
                    for hour in (11, 12):
                        self.assertTrue(cde.repair_closes(
                            repair, {"body": "[DEGRADED]", "ts": at(3, hour, 0)}))

    def test_dedicated_scope_crlf_and_inline_fallback(self):
        repair = {"body": "[REPAIRED] scope: #32245\r\nscope: #31574\r\n"}
        self.assertEqual(cde.repair_scope(repair)[0], {"#31574"})
        repair = {"body": "[REPAIRED] scope: #32245\nscope:\nmesure a 11:00Z : ok"}
        self.assertEqual(cde.repair_scope(repair)[0], {"#32245"})

    def test_inline_requires_immediate_marker_and_recognized_value(self):
        for body in ("[REPAIRED] fixed, scope: #32245",
                     "[REPAIRED] scope: invalid",
                     "[REPAIRED] scope: 25:42Z",
                     "[REPAIRED] scope: 2026-12-28T20:00:00Z",
                     "[REPAIRED] scope: the migration2026 is complete",
                     "[REPAIRED] scope: migration2026",
                     "[REPAIRED] scope: v2.2026abc"):
            with self.subTest(body=body):
                self.assertFalse(cde.repair_scope({"body": body})[2])
        for body in ("[REPAIRED] **portée:** 00:13Z",
                     "[REPAIRED] - scope: #32245",
                     "[REPAIRED] scope: msg-12345678"):
            with self.subTest(body=body):
                self.assertTrue(cde.repair_scope({"body": body})[2])

    def test_fenced_example_is_not_interpreted_as_scope(self):
        body = "[REPAIRED] fixed\n```\n[REPAIRED] scope: #32245\n```"
        self.assertFalse(cde.repair_scope({"body": body})[2])

    def test_inline_id_and_time_match_only_their_targets(self):
        target = {"id": "msg-12345678", "body": "[DEGRADED]", "ts": at(3, 0, 13)}
        other = {"id": "msg-87654321", "body": "[DEGRADED]", "ts": at(3, 0, 14)}
        longer = {"id": "msg-12345678x", "body": "[DEGRADED]", "ts": at(3, 0, 15)}
        for scope in ("msg-12345678", "00:13Z"):
            with self.subTest(scope=scope):
                repair = {"body": f"[REPAIRED] scope: {scope}"}
                self.assertTrue(cde.repair_closes(repair, target))
                self.assertFalse(cde.repair_closes(repair, other))
        repair = {"body": "[REPAIRED] scope: msg-12345678x"}
        self.assertFalse(cde.repair_closes(repair, target))
        self.assertTrue(cde.repair_closes(repair, longer))

    def test_unrecognized_inline_value_closes_the_lane_and_is_warned(self):
        # Le chemin d'avant reste ouvert pour une valeur non reconnue : la
        # lane est fermee en entier, et l'organe le DIT.
        entry = {"lane": "a|ws", "ts": at(3, 1, 45), "tags": ["REPAIRED"],
                 "body": "[REPAIRED] scope: la migration"}
        escalation = {"body": "[DEGRADED] #31574", "ts": at(2, 23, 25)}
        self.assertTrue(cde.repair_closes(entry, escalation))
        notices = cde.inline_scope_notices([entry])
        self.assertEqual(len(notices), 1, notices)
        self.assertIn("portee ecrite hors de sa ligne", notices[0])
        self.assertIn("NON LUE", notices[0])
        self.assertIn("scope: la migration", notices[0])
        self.assertIn("ferme toute la lane", notices[0])


if __name__ == "__main__":
    unittest.main()
