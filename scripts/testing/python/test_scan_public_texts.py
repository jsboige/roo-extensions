"""Guard of scripts/security/scan-public-texts.py: every value below is synthetic."""
import contextlib
import importlib.util
import io
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "security/scan-public-texts.py"
spec = importlib.util.spec_from_file_location("scan_public_texts", SCRIPT)
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)

HEX32 = "7f3a9c5e" * 4
HEX64 = "7f3a9c5e" * 8
MIXED32 = HEX32[:16].upper() + HEX32[16:]  # letters in both cases
MIXED64 = MIXED32 * 2
UUID = "7f3a9c5e-7f3a-9c5e-7f3a-" + "9c5e7f3a" + "9c5e"
OPAQUE = "Qm7Zp2Lw9" + "Tr4Vn6Ks8Hd3Bf5"
SAMPLE_LIKE = "Qm71234" + "Zp2Lw9Tr4"


def names(text, known=None):
    return sorted((kind, name) for kind, name, _ in scan.look(text, known or {}))


class LookTests(unittest.TestCase):
    def test_known_value_whatever_its_shape(self):
        self.assertEqual(names(f"- OWUI: {OPAQUE}", {OPAQUE: "OWUI_KEY"}), [("KNOWN", "OWUI_KEY")])
        self.assertEqual(names("- OWUI: nothing", {OPAQUE: "OWUI_KEY"}), [])

    def test_known_value_is_not_reported_a_second_time_as_a_shape(self):
        value = "sk-" + OPAQUE
        self.assertEqual(names(f"key={value}", {value: "A_KEY"}), [("KNOWN", "A_KEY")])
        self.assertEqual(names(f"key={value}", {OPAQUE: "A_KEY"}), [("KNOWN", "A_KEY")])

    def test_signed_shapes_need_no_word(self):
        cases = {
            "prefixed": ["sk-" + OPAQUE, "ghp_" + "Zq7" * 12, "github_pat_" + "Zq7" * 12, "hf_" + "Zq7" * 12,
                         "AIza" + "Zq7" * 12, "AKIA" + "Q7ZP" * 4, "xoxb-" + OPAQUE, "GOCSPX-" + OPAQUE,
                         "987654321:AA" + "Zq7" * 12],
            "two-part": [HEX32 + "." + OPAQUE[:16]],
            "jwt": ["eyJ" + OPAQUE + ".eyJ" + OPAQUE + "." + OPAQUE],
            "connection password": ["postgres://user:" + OPAQUE + "@host/base"],
        }
        for name, samples in cases.items():
            for sample in samples:
                with self.subTest(name=name, start=sample[:6]):
                    self.assertEqual(names(f"seen here: {sample} today"), [("SHAPE", name)])

    def test_bare_hex_and_uuid_need_a_secret_word_just_before(self):
        for value, name in ((HEX32, "hex"), (HEX32.upper(), "hex"), (MIXED32, "hex"), (HEX64, "hex"),
                            (HEX64.upper(), "hex"), (MIXED64, "hex"), (UUID, "uuid")):
            with self.subTest(name=name, length=len(value)):
                self.assertEqual(names(f"API_KEY={value}"), [("SHAPE", name)])
                self.assertEqual(names(f"la clé : {value}"), [("SHAPE", name)])
                self.assertEqual(names(f"sha256 of the file {value}"), [])
                self.assertEqual(names("key" + " " * 60 + value), [])
                self.assertEqual(names(f"sans secrets, SHA256 : {value}"), [])
                self.assertEqual(names(f"key fingerprint {value}"), [])
        self.assertEqual(names(f"key sha256 {HEX64}", {HEX64: "A_KEY"}), [("KNOWN", "A_KEY")])

    def test_placeholders_are_left_out(self):
        for value in ("sk-your-key-goes-here-please", "sk-" + "x" * 24, "sk-1234567890" + "Q" * 20,
                      "ghp_" + "Zq7" * 5 + "example" + "Zq7" * 5):
            with self.subTest(value=value):
                self.assertEqual(names(f"key {value}"), [])

    def test_names_are_not_keys(self):
        for text in ("docs/services/sk-agent-streamable-http-rollout.md", "sk-agent-3412-streamable-http-rollout",
                     "postgres://postgres:postgres@localhost/x", "postgres://user:mot_de_passe@host/x",
                     "postgres://u:<Zq7Zq7>@host/x", "postgres://u:«Zq7Zq7»@host/x",
                     "postgres://<user:sha256=Zq7…>@host/x", "postgres://u:${PG7PASS}@host/x"):
            with self.subTest(text=text):
                self.assertEqual(names(text), [])
        self.assertEqual(names("sk-" + HEX32), [("SHAPE", "prefixed")])
        self.assertEqual(names("postgres://" + "u:Zq7Zq7@host/x"), [("SHAPE", "connection password")])
        self.assertEqual(names("sk-ant-api03-" + OPAQUE + "-Zq_" + OPAQUE), [("SHAPE", "prefixed")])

    def test_stays_fast_on_a_long_text(self):
        for unit in ("key ", "sk-", "eyJa", "eyJaaaaaaaaaaa.eyJ", "postgres://a:", "7f3a9c5e", "-"):
            text = (unit * 70000)[:70000]
            start = time.perf_counter()
            scan.look(text, {})
            with self.subTest(unit=unit):
                self.assertLess(time.perf_counter() - start, 5)


class FingerprintTests(unittest.TestCase):
    """A key of another lane has no shape here and its value is not held: its fingerprint finds it."""

    def test_a_key_without_a_shape_is_found_in_every_writing(self):
        slashed = OPAQUE[:9] + "/" + OPAQUE[9:] + "=="
        dashed = "-" + OPAQUE + "_"
        cases = [(OPAQUE, text) for text in (
            f"key {OPAQUE} here", f"MINI_API_KEY={OPAQUE}", f'"key": "{OPAQUE}"', f"**{OPAQUE}**", f"`{OPAQUE}`.",
            f"see {OPAQUE}.", f"https://h/v1?a=b&key={OPAQUE}&c=d", f"mini:{OPAQUE}@host", f"(la clé:{OPAQUE})")]
        cases += [(slashed, f"KEY={slashed}"), (slashed, f"key {slashed}"), (dashed, f"key {dashed} here")]
        for value, text in cases:
            with self.subTest(text=text.replace(value, "<key>")):
                marks = {scan.fingerprint(value): "MINI"}
                self.assertEqual(scan.look(text, {}, marks), [("KNOWN", "MINI", scan.fingerprint(value))])
                self.assertEqual(scan.look(text, {}, {"00000000": "OTHER"}), [])

    def test_a_value_held_and_listed_is_reported_once(self):
        marks = {scan.fingerprint(OPAQUE): "LISTED", scan.fingerprint("sk-" + OPAQUE): "PREFIXED"}
        self.assertEqual([hit[:2] for hit in scan.look(f"k={OPAQUE}", {OPAQUE: "HELD"}, marks)], [("KNOWN", "HELD")])
        self.assertEqual([hit[:2] for hit in scan.look(f"k=sk-{OPAQUE}", {}, marks)],
                         [("KNOWN", "PREFIXED")])

    def test_reads_the_list_and_counts_what_it_cannot_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "list.txt"
            path.write_text("# lane\n\nA_KEY " + "AB" * 4 + "\nB_KEY " + "cd" * 32 + "\nC_KEY=" + OPAQUE + "\nD_KEY abc\n",
                            encoding="utf-8")
            self.assertEqual(scan.known_fingerprints(path), ({"ab" * 4: "A_KEY", "cd" * 4: "B_KEY"}, 2))

    def test_stays_fast_on_a_long_text(self):
        for unit in ("a", "a=", "key ", "https://a/b?c=", OPAQUE + " "):
            text = (unit * 70000)[:70000]
            start = time.perf_counter()
            scan.look(text, {}, {"00000000": "OTHER"})
            with self.subTest(unit=unit):
                self.assertLess(time.perf_counter() - start, 5)


class KnownValueTests(unittest.TestCase):
    def test_reads_key_files_and_drops_what_is_no_key(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "keys.env"
            path.write_text("\n".join([
                f"A_API_KEY={OPAQUE}", "B_API_KEY=votre_cle_api_ici_svp", "C_TOKEN=Qm7Zp2Lw9", "PORT=30000000000000",
                "D_API_KEY=" + "a" * 20, "E_SECRET=" + SAMPLE_LIKE, f"PG_URL=postgres://u:{OPAQUE[::-1]}@h/b",
            ]) + "\n", encoding="utf-8")
            known = scan.known_values([path])
        self.assertIn(OPAQUE, known)
        self.assertIn(SAMPLE_LIKE, known)  # `1234` by chance: still a key of ours
        self.assertIn(OPAQUE[::-1], known)
        self.assertFalse({"votre_cle_api_ici_svp", "Qm7Zp2Lw9", "30000000000000", "a" * 20} & set(known))


class ScanTests(unittest.TestCase):
    def run_scan(self, answers, known=None):
        asked = []

        def page(path):
            asked.append(path)
            for key, rows in answers.items():
                if key in path:
                    return rows
            return []
        with contextlib.redirect_stdout(io.StringIO()):
            return scan.scan(("o/r",), known or {}, "2026-01-01T00:00:00Z", page=page), asked

    def test_reads_the_three_lists_title_and_body(self):
        row = {"title": "sk-" + OPAQUE, "body": None, "html_url": "u1"}
        (finds, texts, lost), asked = self.run_scan({"issues?": [row], "pulls/comments?": [
            {"body": "API_KEY=" + HEX32, "html_url": "u2"}]})
        self.assertEqual([(f[0], f[2]) for f in finds], [("u1", "prefixed"), ("u2", "hex")])
        self.assertEqual((texts, lost, len(asked)), (2, 0, 3))
        self.assertTrue(all("since=2026-01-01T00:00:00Z" in path for path in asked))

    def test_follows_the_pages_until_a_short_one(self):
        full = [{"body": "", "html_url": "u"}] * scan.PER_PAGE
        (_, texts, lost), asked = self.run_scan({"issues/comments?since=2026-01-01T00:00:00Z&sort=created&"
                                                 "direction=asc&per_page=100&page=1": full})
        self.assertEqual((texts, lost, len(asked)), (scan.PER_PAGE, 0, 4))

    def test_a_lost_page_is_counted(self):
        (_, _, lost), _ = self.run_scan({"issues/comments?": None})
        self.assertEqual(lost, 1)


class PageTests(unittest.TestCase):
    def test_a_silent_or_broken_answer_is_retried_then_lost(self):
        good = subprocess.CompletedProcess([], 0, stdout="[]")
        broken = subprocess.CompletedProcess([], 0, stdout="<html>")
        refused = subprocess.CompletedProcess([], 1, stdout="[]")
        silent = subprocess.TimeoutExpired("gh", 1)
        with patch.object(scan.shutil, "which", return_value="gh"):
            for answers, expected in (([silent, good], []), ([broken, good], []), ([refused, good], []),
                                      ([silent, broken, refused], None)):
                with patch.object(scan.subprocess, "run", side_effect=answers) as run:
                    self.assertEqual(scan.gh_page("p", wait=0), expected)
                    self.assertGreater(run.call_args.kwargs["timeout"], 0)


class ExitCodeTests(unittest.TestCase):
    def setUp(self):  # never the list of the machine that runs the tests
        guard = patch.object(scan, "FINGERPRINT_FILE", Path("no-such-list"))
        guard.start()
        self.addCleanup(guard.stop)

    def listed(self, content, *options):
        """(exit code, output, texts read) of a run whose fingerprint list holds `content`."""
        row = {"body": f"mini {OPAQUE}", "html_url": "https://place"}
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "list.txt"
            if content is not None:
                path.write_text(content, encoding="utf-8")
            with patch.object(scan, "gh_page", side_effect=lambda _: [row]) as page, \
                    patch.object(scan, "known_values", return_value={OPAQUE[::-1]: "A_KEY"}), \
                    contextlib.redirect_stdout(out):
                named = scan.main(["--secrets-file", "x", "--fingerprints-file", str(path), *options])
                with patch.object(scan, "FINGERPRINT_FILE", path):
                    default = scan.main(["--secrets-file", "x", *options])
        return named, default, out.getvalue(), page.call_count

    def test_the_list_is_read_when_named_and_by_default(self):
        mark = scan.fingerprint(OPAQUE)
        named, default, text, _ = self.listed(f"MINI {mark}\n")
        self.assertEqual((named, default), (2, 2))
        self.assertIn(f"[KNOWN] MINI {mark} https://place", text)
        self.assertNotIn(OPAQUE, text)

    def test_a_list_that_is_not_read_whole_is_not_clean(self):
        self.assertEqual(self.listed("MINI 00000000\n")[:2], (0, 0))
        self.assertEqual(self.listed("MINI 00000000\nbroken\n")[:2], (1, 1))
        self.assertEqual(self.listed(None)[:2], (1, 0))  # named and missing; by default, no list is no fault

    def test_prints_this_seats_fingerprints_and_reads_nothing(self):
        named, _, text, asked = self.listed("", "--print-fingerprints")
        self.assertEqual((named, asked), (0, 0))
        self.assertIn(f"A_KEY {scan.fingerprint(OPAQUE[::-1])}", text)
        self.assertNotIn(OPAQUE[::-1], text)

    def code(self, finds, lost, known):
        out = io.StringIO()
        with patch.object(scan, "scan", return_value=(finds, 3, lost)), \
                patch.object(scan, "known_values", return_value=known), contextlib.redirect_stdout(out):
            return scan.main(["--secrets-file", "x"]), out.getvalue()

    def test_codes(self):
        known = {OPAQUE: "A_KEY"}
        find = [("u", "KNOWN", "A_KEY", "abc")]
        for expected, finds, lost, values in ((0, [], 0, known), (2, find, 0, known), (2, find, 1, known),
                                              (1, [], 1, known), (1, [], 0, {})):
            with self.subTest(finds=len(finds), lost=lost, known=len(values)):
                self.assertEqual(self.code(finds, lost, values)[0], expected)

    def test_a_window_that_reads_nothing_is_refused(self):
        for days in ("0", "-1"):
            with self.subTest(days=days), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                scan.main(["--days", days])

    def test_an_unreadable_key_file_is_not_clean_and_quotes_nothing(self):
        out = io.StringIO()
        with patch.object(scan, "scan", return_value=([], 3, 0)), \
                patch.object(scan, "known_values", side_effect=ValueError(OPAQUE)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(scan.main(["--secrets-file", "x"]), 1)
        self.assertNotIn(OPAQUE, out.getvalue())

    def test_never_prints_a_value(self):
        row = {"body": f"key {OPAQUE} and sk-{OPAQUE[::-1]}", "html_url": "https://place"}
        out = io.StringIO()
        with patch.object(scan, "gh_page", side_effect=lambda path: [row]), \
                patch.object(scan, "known_values", return_value={OPAQUE: "A_KEY"}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(scan.main(["--secrets-file", "x"]), 2)
        text = out.getvalue()
        self.assertIn("[KNOWN] A_KEY", text)
        self.assertIn("[SHAPE] prefixed", text)
        self.assertNotIn(OPAQUE, text)
        self.assertNotIn(OPAQUE[::-1], text)


if __name__ == "__main__":
    unittest.main()
