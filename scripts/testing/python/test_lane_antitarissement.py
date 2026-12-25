#!/usr/bin/env python3
"""Tests unitaires des scripts anti-tarissement (#3675, ADR 016, rework #4103).

Couvre les exigences des reviews PR #3681 et le rework #4103 :
  - fail-closed : panne gh (exit non-nul, timeout, JSON invalide — collecte OU
    verification de claim) => verdict ERROR exit 2, jamais un verdict de fond
    (IDLE_REAL / PASS / grain libre) ;
  - encodage : subprocess.run appele avec encoding="utf-8" errors="replace"
    (fix crash cp1252 Windows sur titres accentues, po-2027 16/09) ;
  - filtre machine par flag : SUPPRIME (ADR 016), argparse doit rejeter ;
  - verdicts : IDLE_REAL / PICK / ALL_CLAIMED / PASS / FAIL, exit codes associes ;
  - le compteur backlog ne mesure que l'urne grain (approved/bug/investigation) ;
  - #4103 : graine par lane et creneau (sha256, jamais hash()), liste ordonnee
    sans remise, saut des claims etrangers (reutilise check_issue_claim) et des
    etiquettes de lane myia-*, elargissement ALL_CLAIMED, unlabelled_open.

Stdlib uniquement (unittest + mock) — invoque par
scripts/testing/unit/lane-antitarissement.Tests.ps1 (job CI unit-pester).
"""
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import unittest
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve()
SCHEDULING_DIR = HERE.parents[2] / "scheduling"
sys.path.insert(0, str(SCHEDULING_DIR))

import pick_idle_grain as picker  # noqa: E402
import test_cycle_end as tce  # noqa: E402

REPOS = ["jsboige/roo-extensions", "jsboige/jsboige-mcp-servers"]


# --- fixtures REST du picker (#4103 : une collecte par depot) -----------------


def rest_page(items):
    """Fake `gh api --paginate --jq '.[]'` : un objet JSON compact par ligne."""
    return SimpleNamespace(
        stdout="\n".join(json.dumps(i) for i in items), stderr="", returncode=0
    )


def rest_issue(number, labels, title="issue"):
    """Item REST brut (snake_case) tel que repos/{repo}/issues le sert."""
    return {
        "number": number,
        "title": title,
        "labels": [{"name": l} for l in labels],
        "assignees": [],
        "created_at": "2026-09-01T00:00:00Z",
        "updated_at": "2026-09-15T00:00:00Z",
    }


def rest_pr(number, title="pr", labels=(), body=""):
    """Item REST brut d'une PR : la cle `pull_request` la distingue d'une issue."""
    return {**rest_issue(number, list(labels), title),
            "body": body,
            "pull_request": {"url": f"https://api.github.com/repos/x/pulls/{number}"}}


def merged_pr(number, hours_ago=2.0):
    """PR fusionee dans la fenetre 24h de test_cycle_end (bornes horloge reelle
    — pas de mock de datetime : _parse_ts en depend, #4150 lot 4b)."""
    ts = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    return {"number": number, "merged_at": ts, "updated_at": ts}


def claim_comment(machine, hours=1.0):
    """Commentaire [CLAIMED] horodate serveur, age de `hours` heures."""
    return {
        "createdAt": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
        "body": f"[CLAIMED] {machine} -- work in progress",
    }


def comment_at(body, hours=1.0):
    """Commentaire horodate serveur, age de `hours` heures (corps libre)."""
    return {
        "createdAt": (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(),
        "body": body,
    }


def result_comment(machine, hours=1.0):
    """Commentaire [RESULT] de livraison, age de `hours` heures."""
    return comment_at(f"[RESULT] {machine} -- delivered, PR merged", hours)


NO_CLAIM = {"state": "OPEN", "comments": []}


@contextmanager
def no_claims():
    """Aucun claim actif sur les candidats parcourus (fetch issue borde)."""
    with mock.patch.object(
        picker.check_issue_claim, "fetch_issue", return_value=NO_CLAIM
    ):
        yield


def run_main(module, argv):
    """Invoque module.main() avec argv patched, capture stdout, retourne (code, stdout)."""
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["prog"] + argv), redirect_stdout(out):
        code = module.main()
    return code, out.getvalue()


class PickerFailClosed(unittest.TestCase):
    """Panne instrument => ERROR exit 2, jamais IDLE_REAL/PICK (bloquant 2)."""

    def _run_with(self, side_effect):
        with mock.patch("subprocess.run", side_effect=side_effect):
            return run_main(picker, ["--json"])

    def test_gh_nonzero_exit_yields_error_exit2(self):
        exc = subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 403: rate limit")
        code, out = self._run_with(exc)
        self.assertEqual(code, 2)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ERROR")
        self.assertIn("rate limit", json.dumps(data))
        self.assertIsNone(data["pick"])

    def test_timeout_yields_error_exit2(self):
        exc = subprocess.TimeoutExpired(cmd=["gh"], timeout=60)
        code, out = self._run_with(exc)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["verdict"], "ERROR")

    def test_invalid_json_yields_error_exit2(self):
        code, out = self._run_with(
            [SimpleNamespace(stdout="gh: not json", stderr="", returncode=0)] * 2
        )
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["verdict"], "ERROR")

    def test_partial_repo_failure_is_error_not_idle(self):
        # R1 collecte OK, R2 en panne => aucun verdict de fond (fail-closed
        # sur panne PARTIELLE : le pool n'est pas declare vide).
        seq = [
            rest_page([rest_issue(1, ["approved"])]),  # R1
            subprocess.CalledProcessError(128, ["gh"], stderr="network"),  # R2
        ]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["verdict"], "ERROR")

    def test_claim_check_failure_is_error_not_free(self):
        # #4103 : un claim ILLISIBLE est une panne d'instrument, jamais un
        # grain libre - sinon le picker recommanderait une collision certaine.
        seq = [rest_page([rest_issue(31, ["approved"])]), rest_page([])]

        def boom(number, repo):
            raise RuntimeError("gh issue view failed (exit 1): rate limit")

        with mock.patch("subprocess.run", side_effect=seq), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", side_effect=boom):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["verdict"], "ERROR")


class PickerVerdicts(unittest.TestCase):
    """Collecte reussie : verdicts de fond uniquement."""

    def test_empty_success_yields_idle_real_exit0(self):
        with mock.patch("subprocess.run", side_effect=[rest_page([])] * 2):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "IDLE_REAL")
        self.assertEqual(data["grain"], 0)

    def test_unlabelled_open_counts_open_issues_without_urn_label(self):
        # #4103 : le trou du pool rendu visible. Une issue `harness` (pas un
        # label d'urne), non gatee, non epic -> comptee. Une issue gatee ne
        # gonfle pas le compteur ; une PR n'est pas une issue ouverte.
        page = [
            rest_issue(1, ["harness"]),
            rest_issue(2, ["needs-approval"]),
            rest_issue(3, ["approved"]),
            rest_pr(9, "fix"),
        ]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), no_claims():
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["unlabelled_open"], 1)

    def test_grain_pick_with_accented_title(self):
        # Titre UTF-8 accentue + fleche : doit traverser sans crash et
        # ressortir intact dans le JSON (classe de defaut cp1252).
        title = "Issue périmée → corriger le pool"
        seq = [rest_page([rest_issue(42, ["approved"], title)]), rest_page([])]
        with mock.patch("subprocess.run", side_effect=seq), no_claims():
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["urn"], "grain")
        self.assertEqual(data["pick"]["title"], title)

    def test_epic_label_goes_to_umbrella_not_grain(self):
        seq = [rest_page([rest_issue(7, ["epic"])]), rest_page([])]
        with mock.patch("subprocess.run", side_effect=seq), no_claims():
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["grain"], 0)
        self.assertEqual(data["umbrella"], 1)
        self.assertEqual(data["urn"], "umbrella")

    def test_needs_approval_is_in_no_urn(self):
        seq = [rest_page([rest_issue(9, ["needs-approval"])]), rest_page([])]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "IDLE_REAL")

    def test_frozen_is_in_no_urn_even_with_a_grain_label(self):
        # #3381 : `frozen` gele l'issue par decision ; un label actionnable
        # porte en meme temps ne doit pas la remettre dans l'urne grain.
        seq = [rest_page([rest_issue(11, ["approved", "frozen"]),
                          rest_issue(12, ["epic", "frozen"])]), rest_page([])]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "IDLE_REAL")

    def test_gated_labels_are_in_no_urn_even_with_a_grain_label(self):
        # Mesure 03/10 (po-204) : #4038 (bug + needs-approval) a ete pickee
        # au 1er tirage alors que le contrat du module met les labels
        # d'attente hors de toute urne. Le cas label-seul etait couvert ;
        # la CO-OCCURRENCE ne l'etait pas (symetrique du cas frozen).
        seq = [rest_page([
            rest_issue(21, ["bug", "needs-approval"]),
            rest_issue(22, ["investigation", "deferred"]),
            rest_issue(23, ["approved", "blocked-on-gate"]),
            rest_issue(24, ["epic", "needs-approval"]),
        ]), rest_page([])]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "IDLE_REAL")

    def test_pick_reports_which_repo_it_came_from(self):
        # Mesure po-2026 03/10 ([FRICTION] c.72) : #608 existe dans les DEUX
        # depots avec des contenus differents - un pick sans champ repo envoie
        # l'agent faire son grounding sur la mauvaise issue (reflexe gh issue
        # view sur le depot parent).
        seq = [rest_page([]),
               rest_page([rest_issue(608, ["bug"], "fix(infrastructure): Move qdrant-snapshots")])]
        with mock.patch("subprocess.run", side_effect=seq), no_claims():
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["urn"], "grain")
        self.assertEqual(data["pick"]["repo"], "jsboige/jsboige-mcp-servers")
        self.assertEqual(data["pick"]["number"], 608)

    def test_delivered_candidate_carries_repo_and_is_never_picked(self):
        # Miroir du cas grain pour l'urne delivered : les PRs submod vivent
        # dans le depot fils - un candidat delivered sans champ repo envoie
        # l'agent reviewer la PR au mauvais depot (suite #4047, snippet
        # promis en review par web2). #4103 : la PR arrive dans la MEME
        # reponse REST (cle `pull_request`), pas d'appel pr list.
        # Contrat c.309 : la PR est tiree comme CANDIDAT puis ECARTEE (une PR
        # n'est pas un grain) - un pool qui ne contient que des PRs rend donc
        # ALL_CLAIMED, jamais PICK.
        seq = [rest_page([]), rest_page([rest_pr(77, "fix(server): condensation guard")])]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ALL_CLAIMED")
        self.assertIsNone(data["pick"])
        cand = data["candidates"][0]
        self.assertEqual(cand["urn"], "delivered")
        self.assertEqual(cand["repo"], "jsboige/jsboige-mcp-servers")
        self.assertEqual(cand["number"], 77)
        self.assertTrue(cand["skipped"])
        self.assertIn("open PR", cand["reason"])

    def test_subprocess_utf8_replacement_kwargs(self):
        # Fix bloquant 1 (po-2027) : sans encoding="utf-8" errors="replace",
        # text=True decode stdout en cp1252 sous Windows => UnicodeDecodeError
        # sur tout titre accentue. Le fix vit dans les kwargs de l'appel.
        with mock.patch("subprocess.run", side_effect=[rest_page([])] * 2) as run:
            run_main(picker, ["--json"])
        self.assertGreaterEqual(len(run.call_args_list), 2)
        for call in run.call_args_list:
            self.assertEqual(call.kwargs.get("encoding"), "utf-8")
            self.assertEqual(call.kwargs.get("errors"), "replace")


class PickerZeroWeightUrns(unittest.TestCase):
    """`--weights` a zero sur des urnes : verdict lisible, jamais ZeroDivisionError.

    Mesure web1 25/12 (c.980) : `--weights 'grain:0,umbrella:0,delivered:1'`
    sur un pool ou l'urne delivered s'epuise -> le second tirage (elargissement)
    ne trouve que des urnes a poids nul : `total = 0`, puis `poids / total` ->
    ZeroDivisionError, exit 1, traceback. Un pool non tirable n'est pas une
    panne : il a son verdict (`NO_DRAWABLE_URN`), distinct d'`ALL_CLAIMED`
    (pool sature de claims).
    """

    ZERO = "grain:0,umbrella:0,delivered:1"

    def test_zero_weights_yield_no_drawable_urn_not_a_crash(self):
        page = [rest_issue(101, ["approved"]), rest_issue(102, ["epic"])]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), no_claims():
            code, out = run_main(picker, ["--json", "--weights", self.ZERO])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "NO_DRAWABLE_URN")
        self.assertIsNone(data["pick"])
        self.assertEqual(data["zero_weight_urns"], ["grain", "umbrella"])

    def test_a_zero_weight_urn_does_not_block_a_drawable_one(self):
        # La garde s'arrete sur le POIDS TOTAL nul, pas sur la presence d'une
        # urne a poids nul : une urne tirable reste tiree.
        page = [rest_issue(103, ["approved"]), rest_issue(104, ["epic"])]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), no_claims():
            code, out = run_main(picker, ["--json", "--weights", "grain:0,umbrella:2,delivered:1"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["urn"], "umbrella")
        self.assertEqual(data["pick"]["number"], 104)

    def test_all_claimed_stays_all_claimed_with_default_weights(self):
        # Non-regression : le verdict `ALL_CLAIMED` (pool sature de claims) ne
        # doit pas devenir `NO_DRAWABLE_URN` par l'ajout de la garde.
        page = [rest_issue(71, ["approved"]), rest_issue(72, ["approved"])]
        claimed = {"state": "OPEN", "comments": [claim_comment("myia-po-2024", hours=2.0)]}
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=claimed), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--top", "1", "--seed", "5"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ALL_CLAIMED")
        self.assertNotIn("zero_weight_urns", data)

    def test_text_output_reports_the_no_drawable_urn_verdict(self):
        page = [rest_issue(105, ["approved"])]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), no_claims():
            code, out = run_main(picker, ["--weights", self.ZERO])
        self.assertEqual(code, 0)
        self.assertIn("[NO-DRAWABLE-URN]", out)
        self.assertNotIn("[ALL-CLAIMED]", out)


class TestCycleEndFailClosed(unittest.TestCase):
    def test_gh_error_yields_error_exit2(self):
        exc = subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 403: rate limit")
        with mock.patch("subprocess.run", side_effect=exc):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 2)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ERROR")
        self.assertIn("rate limit", json.dumps(data))

    def test_partial_failure_backlog_ok_delivery_panics_is_error(self):
        # #4150 lot 4b : la collecte items passe (backlog rendu), la page
        # merged R2 expire — aucune livraison rendue, aucun verdict de fond.
        seq = [
            rest_page([rest_issue(1, ["approved"])]),  # items R1
            rest_page([]),                             # items R2
            rest_page([]),                             # merged R1 (page vide -> arret)
            subprocess.TimeoutExpired(cmd=["gh"], timeout=60),  # merged R2
        ]
        with mock.patch("subprocess.run", side_effect=seq):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["verdict"], "ERROR")


class TestCycleEndVerdicts(unittest.TestCase):
    def _seq(self, items_r1, items_r2, merged_r1, merged_r2):
        """Ordre des appels gh REST de test_cycle_end (#4150 lot 4b) : items
        r1/r2 (issues + PRs de la meme collecte — couverture D3 #3381 et
        ouvertes de la fenetre sans appel supplementaire), puis merged r1/r2.
        Une page merged non vide et fraiche n'arrete pas tot : la page 2 vide
        qui suit ferme la boucle de pagination."""
        def merged_calls(merged):
            return [rest_page(merged), rest_page([])] if merged else [rest_page([])]
        return ([rest_page(items_r1), rest_page(items_r2)]
                + merged_calls(merged_r1) + merged_calls(merged_r2))

    def test_empty_backlog_no_delivery_pass(self):
        with mock.patch("subprocess.run", side_effect=self._seq([], [], [], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PASS")
        self.assertEqual(data["backlog_grain"], 0)

    def test_backlog_and_fleet_delivery_pass(self):
        with mock.patch("subprocess.run",
                        side_effect=self._seq([rest_issue(1, ["approved"])], [],
                                              [merged_pr(5)], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PASS")
        self.assertEqual(data["prs_delivered_fleet"], 1)

    def test_backlog_no_delivery_fail_exit1(self):
        # La PR ouverte 2 rode dans items R1 avec son created_at par defaut
        # (2026-09-01, hors fenetre) : ouverte != livree, le backlog grain
        # sans livraison rend FAIL.
        with mock.patch("subprocess.run",
                        side_effect=self._seq(
                            [rest_issue(1, ["bug"]), rest_pr(2, "stale opened")],
                            [], [], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "FAIL")
        self.assertEqual(data["backlog_grain"], 1)
        self.assertEqual(data["prs_delivered_fleet"], 0)

    def test_backlog_counts_only_grain_labels(self):
        # Le compteur ne mesure QUE l'urne grain : une issue needs-approval
        # ne doit ni gonfler le backlog ni pretendre etre compte (le test
        # ne rapporte que ce qu'il mesure).
        with mock.patch("subprocess.run",
                        side_effect=self._seq([rest_issue(3, ["needs-approval"])],
                                              [], [], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["backlog_grain"], 0)
        self.assertEqual(data["verdict"], "PASS")

    def test_backlog_skips_gated_or_frozen_issues_carrying_a_grain_label(self):
        # Co-occurrence (mesure 03/10, #4038) : un label d'attente ou de gel
        # porte AVEC un label actionnable ne doit ni gonfler le backlog ni
        # contredire le picker (ADR 016) - sinon le test presse la lane vers
        # des grains non actionnables. frozen inclus : parite #3381/#3809.
        gated = [rest_issue(3, ["bug", "needs-approval"]),
                 rest_issue(4, ["investigation", "deferred"]),
                 rest_issue(5, ["approved", "blocked-on-gate"]),
                 rest_issue(6, ["approved", "frozen"])]
        with mock.patch("subprocess.run",
                        side_effect=self._seq(gated, [], [], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["backlog_grain"], 0)
        self.assertEqual(data["verdict"], "PASS")

    def test_approved_no_pr_word_boundary_coverage(self):
        # #3381 D3 : couverture = frontiere de mot sur le numero dans le titre
        # de la PR. "#71" ne couvre PAS l'issue 7 (mesure 05/09 : le flou
        # --search GitHub, ici remplace par un scan regex local des titres).
        # #4150 lot 4b : les PRs ouvertes arrivent dans la MEME page items que
        # les issues (cle `pull_request`) — "#8 fix" couvre 8 ; "#71" non 7.
        items_r1 = [
            rest_issue(7, ["approved"]), rest_issue(8, ["approved"]),
            rest_pr(101, "fix(#8): covered"), rest_pr(102, "ref #71 for other"),
        ]
        with mock.patch("subprocess.run",
                        side_effect=self._seq(items_r1, [], [merged_pr(5)], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PASS")
        nos = [(i["repo"], i["number"]) for i in data["approved_no_pr"]]
        self.assertIn(("jsboige/roo-extensions", 7), nos)
        self.assertNotIn(("jsboige/roo-extensions", 8), nos)

    def test_approved_no_pr_gated_excluded(self):
        # Une approved portant un label de gel ne doit pas apparaitre dans la
        # vue D3 (meme filtre que le backlog).
        gated_and_clean = [rest_issue(3, ["approved", "needs-approval"]),
                           rest_issue(9, ["approved"])]
        with mock.patch("subprocess.run",
                        side_effect=self._seq(gated_and_clean, [], [merged_pr(5)], [])):
            code, out = run_main(tce, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["backlog_grain"], 1)
        self.assertEqual([i["number"] for i in data["approved_no_pr"]], [9])


class GatedLabelDriftGuard(unittest.TestCase):
    """Dispatch c2300 item 3 (po-204) : la liste des labels bloquants vit a
    4 endroits (picker, garde worker, requete Zoo, test_cycle_end). Le picker
    retire un grain gated du vivier ; le worker autonome ne doit JAMAIS
    pouvoir prendre ce que le picker a ecarte — sinon la porte que le label
    pose est tenue d'un cote et ouverte de l'autre. Chaque label exclu par
    le picker (GATED | FROZEN) doit donc etre exclu par
    start-claude-worker.ps1 : requete serveur `-label:X` OU garde aval
    `$LabelNames -contains "X"`."""

    def _worker_covers(self, label, worker_src):
        server_side = f"-label:{label}" in worker_src
        guard_side = f'$LabelNames -contains "{label}"' in worker_src
        return server_side or guard_side

    def test_every_picker_excluded_label_is_excluded_by_the_worker(self):
        worker_path = SCHEDULING_DIR / "start-claude-worker.ps1"
        worker_src = worker_path.read_text(encoding="utf-8")
        excluded = picker.GATED_LABELS | picker.FROZEN_LABELS
        # Un ensemble vide rendrait le garde muet (toujours vert) : l'assert
        # echoue plutot que de certifier une couverture vide.
        self.assertTrue(excluded, "GATED|FROZEN vides : le garde ne testerait rien")
        uncovered = sorted(
            lbl for lbl in excluded if not self._worker_covers(lbl, worker_src)
        )
        self.assertEqual(
            uncovered, [],
            f"labels exclus par le picker mais prenables par le worker: {uncovered}",
        )


class MachineFlagRemoved(unittest.TestCase):
    """--machine supprime (ai-01 CR point 2) : argparse doit rejeter."""

    def _cli(self, script):
        proc = subprocess.run(
            [sys.executable, str(SCHEDULING_DIR / script), "--machine", "myia-po-2025"],
            capture_output=True, timeout=30,
        )
        return proc

    def test_picker_rejects_machine(self):
        proc = self._cli("pick_idle_grain.py")
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"unrecognized arguments", proc.stderr)

    def test_cycle_end_rejects_machine(self):
        proc = self._cli("test_cycle_end.py")
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"unrecognized arguments", proc.stderr)


class PickerConsoleEncoding(unittest.TestCase):
    """Sortie texte sur console Windows cp1252 (mesure web2 04/10, cycle c.24).

    #3675/#3681 a corrige la LECTURE de stdout gh (decodage UTF-8
    errors='replace'). L'ECRITURE du mode texte restait sur l'encodage de la
    console : un titre portant '→' (U+2192, absent de cp1252) tuait le
    -dry-run, precisement le mode qui sert a choisir quand le tirage rend un
    candidat deja pris (mesure du cycle : deux candidats ecartes d'affilee
    sans pouvoir lire la liste des autres).
    """

    def _cp1252_console(self):
        """Vraie console cp1252 stricte (pas un mock) : BytesIO + TextIOWrapper."""
        raw = io.BytesIO()
        return raw, io.TextIOWrapper(raw, encoding="cp1252", errors="strict")

    def test_dry_run_text_output_survives_cp1252_console(self):
        title = "Stack audio OWUI : 2e panne post-reboot → restart-policy"
        seq = [rest_page([rest_issue(3896, ["bug"], title)]), rest_page([])]
        raw, console = self._cp1252_console()
        # Pas de redirect_stdout ici : il masquerait l'encodage reel derriere
        # un StringIO, qui accepte tout et rendrait le test faussement vert.
        with mock.patch("subprocess.run", side_effect=seq), no_claims(), \
                mock.patch.object(sys, "argv", ["prog", "--dry-run"]), \
                mock.patch.object(sys, "stdout", console):
            code = picker.main()
            console.flush()
        self.assertEqual(code, 0)
        self.assertIn("3896", raw.getvalue().decode("cp1252", "replace"))


class CandidateSkipRules(unittest.TestCase):
    """#4103 : la lane parcourt la liste ordonnee jusqu'au premier grain libre.

    Claims etrangers actifs (ADR 017, reutilises via check_issue_claim) et
    etiquettes de lane myia-* ecartent un candidat ; la liste rend la raison.
    """

    def test_foreign_claim_is_skipped_and_next_candidate_returned(self):
        # Fixture sans reseau : 51 claimed par myia-po-2025 (1 h, actif),
        # 52 libre -> pick = 52 quelle que soit l'ordre du tirage, et l'entree
        # de 51 porte la raison des qu'elle est parcourue.
        page = [rest_issue(51, ["approved"]), rest_issue(52, ["approved"])]
        claimed = {"state": "OPEN", "comments": [claim_comment("myia-po-2025", hours=1.0)]}

        def fetch(number, repo):
            return claimed if int(number) == 51 else NO_CLAIM

        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", side_effect=fetch), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--top", "2", "--seed", "7"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["pick"]["number"], 52)
        c51 = next(c for c in data["candidates"] if c["number"] == 51)
        self.assertTrue(c51["skipped"])
        self.assertIn("myia-po-2025", c51["reason"])

    def test_stale_claim_does_not_skip(self):
        # > 24 h : STALE au sens du guard (ADR 017), pas bloquant - le nouveau
        # claimant pose son propre [CLAIMED], il ne doit pas etre prive du grain.
        page = [rest_issue(53, ["approved"])]
        stale = {"state": "OPEN", "comments": [claim_comment("myia-po-2025", hours=30.0)]}
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=stale), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--seed", "3"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertFalse(data["candidates"][0]["skipped"])

    def test_machine_labelled_issue_is_skipped(self):
        # Etiquette de lane etrangere : ecarte SANS lecture de claim (donnee
        # locale, pas d'appel API). 62 est l'unique grain libre -> pick = 62.
        page = [rest_issue(61, ["approved", "myia-po-2026"]), rest_issue(62, ["approved"])]

        def fetch(number, repo):
            # 62 (libre, sans etiquette de lane) a droit a sa lecture de claim ;
            # 61 doit etre ecarte AVANT toute lecture.
            self.assertNotEqual(number, "61", "61 doit etre ecarte sans lecture de claim")
            return NO_CLAIM

        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", side_effect=fetch), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            # seed 1 verifie deterministiquement que 61 est PARCOURU avant 62 :
            # l'ecart doit se produire, pas seulement etre possible.
            code, out = run_main(picker, ["--json", "--top", "2", "--seed", "1"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["pick"]["number"], 62)
        c61 = next(c for c in data["candidates"] if c["number"] == 61)
        self.assertTrue(c61["skipped"])
        self.assertIn("myia-po-2026", c61["reason"])

    def test_all_claimed_verdict_when_pool_fully_taken(self):
        # Les K candidats pris -> elargissement au pool entier dans l'ordre du
        # tirage ; rien de libre -> ALL_CLAIMED exit 0 (ni IDLE_REAL ni ERROR),
        # chaque ecart rendu avec sa raison. --top 1 force l'elargissement.
        page = [rest_issue(71, ["approved"]), rest_issue(72, ["approved"])]
        claimed = {"state": "OPEN", "comments": [claim_comment("myia-po-2024", hours=2.0)]}
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=claimed), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--top", "1", "--seed", "5"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ALL_CLAIMED")
        self.assertIsNone(data["pick"])
        self.assertEqual(len(data["candidates"]), 2)
        self.assertTrue(all(c["skipped"] for c in data["candidates"]))
        self.assertTrue(all("claim" in (c["reason"] or "") for c in data["candidates"]))

    def test_delivered_pr_is_skipped_as_a_pr_not_for_its_machine_label(self):
        # Une PR portant l'etiquette d'une autre lane : le motif d'ecart est la
        # nature PR (contrat c.309), PAS l'etiquette - la regle PR court-
        # circuite avant toute logique de lane (aucun appel de claim, ADR 016).
        page = [rest_pr(91, "fix(#x): lane po-2026 work", labels=["myia-po-2026"])]
        with mock.patch("subprocess.run", side_effect=[rest_page([]), rest_page(page)]), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--seed", "13"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ALL_CLAIMED")
        self.assertEqual(data["candidates"][0]["urn"], "delivered")
        self.assertTrue(data["candidates"][0]["skipped"])
        self.assertIn("open PR", data["candidates"][0]["reason"])
        self.assertNotIn("machine label", data["candidates"][0]["reason"])

    def test_same_machine_other_workspace_claim_skips(self):
        # AC #4114 : le claim de l'AUTRE workspace de SA machine ecarte le
        # grain -- le picker classifie sur l'identite LANE, pas la machine.
        item = picker.normalize_rest_item(rest_issue(63, ["approved"]), REPOS[0])
        claimed = {"state": "OPEN",
                   "comments": [claim_comment("myia-po-2027:CoursIA-2", hours=1.0)]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=claimed):
            skip, reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertTrue(skip)
        self.assertIn("myia-po-2027:CoursIA-2", reason)

    def test_own_lane_claim_same_workspace_is_resumable(self):
        # Miroir : le claim de SA lane (meme machine, meme workspace) n'ecarte
        # pas le grain -- reprise, pas collision.
        item = picker.normalize_rest_item(rest_issue(64, ["approved"]), REPOS[0])
        claimed = {"state": "OPEN",
                   "comments": [claim_comment("myia-po-2027:roo-extensions", hours=1.0)]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=claimed):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertFalse(skip)

    def test_own_lane_id_composes_machine_and_workspace(self):
        # #4114 : l'identite de lecture de claims est la lane, workspace par
        # walk-up toplevel ; degrade en machine seule hors depot.
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}), \
                mock.patch.object(picker.check_issue_claim, "detect_workspace",
                                  return_value="roo-extensions"):
            self.assertEqual(picker.own_lane_id(), "myia-po-2027:roo-extensions")
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}), \
                mock.patch.object(picker.check_issue_claim, "detect_workspace",
                                  return_value=""):
            self.assertEqual(picker.own_lane_id(), "myia-po-2027")


class OwnServedSkipRules(unittest.TestCase):
    """Dispatch ai01-c34 (friction OWN_CLAIM, 2 lanes le 21/10) : le picker ne
    doit pas resservir a une lane un grain qu'elle a DEJA livre -- dernier
    marqueur [RESULT]/[RELEASED] de SA lane, sans autre acteur depuis.
    """

    def test_own_served_without_followup_skips(self):
        # Cas #2767/#4286 : [CLAIMED] puis [RESULT] de MA lane, rien depuis.
        # Le claim est ferme par le RESULT (released au sens du guard) : sans
        # ce fix le grain ressortait LIBRE et refaisait un travail livre.
        item = picker.normalize_rest_item(rest_issue(81, ["approved"]), REPOS[0])
        served = {"state": "OPEN", "comments": [
            claim_comment("myia-po-2027:roo-extensions", hours=30.0),
            result_comment("myia-po-2027:roo-extensions", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=served):
            skip, reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertTrue(skip)
        self.assertIn("own served", reason)

    def test_own_served_with_foreign_followup_is_free(self):
        # Une AUTRE lane re-prend le grain apres notre livraison -> re-prenable
        # (le re-engagement exterieur est le signal qui rouvre le grain). Review
        # #4313 : le signal doit porter un marqueur RECONNU par le guard ADR 017
        # (CLAIMED/RESULT/DONE/...), pas un ACK de protocole intercom.
        item = picker.normalize_rest_item(rest_issue(82, ["approved"]), REPOS[0])
        reopened = {"state": "OPEN", "comments": [
            result_comment("myia-po-2027:roo-extensions", hours=3.0),
            # RESULT (pas CLAIMED) : un CLAIMED d'une autre lane serait un claim
            # actif ETRANGER -- skip legitime par l'AUTRE regle, pas celle-ci.
            result_comment("myia-ai-01:roo-extensions", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=reopened):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertFalse(skip)

    def test_own_served_with_markerless_foreign_comment_still_skips(self):
        # TRADE-OFF explicite du remede NanoClaw (review #4313) : un commentaire
        # SANS marqueur reconnu -- meme d'une autre machine ([ACK] n'est pas un
        # marqueur du guard) -- est NEUTRE et ne rouvre plus. Un humain qui
        # commente sans marqueur ne rouvre plus non plus : assume.
        item = picker.normalize_rest_item(rest_issue(88, ["approved"]), REPOS[0])
        ack = {"state": "OPEN", "comments": [
            result_comment("myia-po-2027:roo-extensions", hours=3.0),
            comment_at("[ACK] myia-ai-01:roo-extensions -- arbitrage rendu", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=ack):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertTrue(skip)

    def test_other_lane_served_does_not_skip(self):
        # Frontiere du fix : le RESULT d'une AUTRE lane ne declenche pas le
        # skip own-served -- la reprise du travail d'un tiers releve du
        # coordinateur, pas d'une regle du picker (scope strict).
        item = picker.normalize_rest_item(rest_issue(83, ["approved"]), REPOS[0])
        other = {"state": "OPEN", "comments": [
            result_comment("myia-po-2025:roo-extensions", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=other):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertFalse(skip)

    def test_own_reclaim_after_result_is_free(self):
        # Review #4313 (defaut 1) : un [CLAIMED] de MA lane POSTERIEUR a notre
        # RESULT rouvre le grain -- ma lane vient de le re-prendre (worker #4314 :
        # `[RESULT] lane: FAIL` + `[CLAIMED] lane -- held:` dans le MEME commentaire,
        # traite par le fold ligne-par-ligne : le CLAIMED, plus bas, gagne).
        item = picker.normalize_rest_item(rest_issue(84, ["approved"]), REPOS[0])
        reclaimed = {"state": "OPEN", "comments": [
            result_comment("myia-po-2027:roo-extensions", hours=3.0),
            claim_comment("myia-po-2027:roo-extensions", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=reclaimed):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertFalse(skip)

    def test_own_reclaim_in_same_comment_as_result_is_free(self):
        # Format worker #4314 : RESULT puis CLAIMED de MA lane dans le meme
        # commentaire -- le hold du worker ne doit pas etre saute.
        item = picker.normalize_rest_item(rest_issue(85, ["approved"]), REPOS[0])
        held = {"state": "OPEN", "comments": [
            claim_comment("myia-po-2027:roo-extensions", hours=5.0),
            comment_at(
                "[RESULT] myia-po-2027:roo-extensions: FAIL -- diagnostic partiel\n"
                "[CLAIMED] myia-po-2027:roo-extensions -- held: reprise planifiee",
                hours=1.0,
            ),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=held):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertFalse(skip)

    def test_markerless_addendum_after_result_still_skips(self):
        # Review #4313 (defaut 2) : le fil #4286 se terminait par un addendum
        # SANS marqueur de la lane elle-meme (07:13:46Z) -- l'ancien helper le
        # comptait comme "autre acteur" et rendait LIBRE. Remede NanoClaw : seul
        # un marqueur d'une AUTRE lane rouvre ; un commentaire sans marqueur est
        # neutre (TRADE-OFF documente : un humain sans marqueur ne rouvre plus).
        item = picker.normalize_rest_item(rest_issue(86, ["approved"]), REPOS[0])
        addendum = {"state": "OPEN", "comments": [
            result_comment("myia-po-2027:roo-extensions", hours=3.0),
            comment_at(
                "Complement de mesure : le ratio est remonte a 6h apres le restart.",
                hours=1.0,
            ),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=addendum):
            skip, _reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertTrue(skip)

    def test_own_done_marker_skips(self):
        # Review #4313 : [DONE] <lane> est un levier de verrou documente --
        # elargir OWN_SERVED_MARKERS a DONE (et DELIVERED), pas seulement
        # RESULT/RELEASED.
        item = picker.normalize_rest_item(rest_issue(87, ["approved"]), REPOS[0])
        done = {"state": "OPEN", "comments": [
            claim_comment("myia-po-2027:roo-extensions", hours=30.0),
            comment_at("[DONE] myia-po-2027:roo-extensions -- cycle solde", hours=1.0),
        ]}
        with mock.patch.object(picker.check_issue_claim, "fetch_issue", return_value=done):
            skip, reason = picker.check_candidate(
                "grain", item, "myia-po-2027", "myia-po-2027:roo-extensions"
            )
        self.assertTrue(skip)
        self.assertIn("own served", reason)


class LaneSeedDivergence(unittest.TestCase):
    """#4103 : deux machines tirent des listes differentes sur le meme pool."""

    @classmethod
    def setUpClass(cls):
        items = [picker.normalize_rest_item(rest_issue(n, ["approved"]), "jsboige/roo-extensions")
                 for n in (101, 102, 103, 104)]
        items.append(picker.normalize_rest_item(rest_issue(201, ["epic"]), "jsboige/roo-extensions"))
        items.append(picker.normalize_rest_item(rest_pr(301, "fix"), "jsboige/roo-extensions"))
        cls.buckets, _unlabelled, _total = picker.bucketize_items(items)

    def test_derive_seed_is_stable_sha256_not_hash(self):
        # Precisation analyst #4103 : le condense doit etre la formule sha256
        # documentee (stable d'un processus a l'autre), JAMAIS hash() - le
        # hash Python d'une chaine est sale par processus (PYTHONHASHSEED).
        digest = hashlib.sha256(b"myia-po-2027").digest()
        expected = int.from_bytes(digest[:8], "big") ^ 512034
        self.assertEqual(picker.derive_seed("myia-po-2027", 512034), expected)
        self.assertNotEqual(
            picker.derive_seed("myia-po-2025", 100),
            picker.derive_seed("myia-po-2026", 100),
        )

    def test_two_machines_diverge_over_slots(self):
        # AC #4103 : sur un pool fixe, deux machines donnent des premiers
        # tirages differents au moins une fois sur un echantillon >= 20
        # creneaux. Deterministe : seeds fixes (sha256 + slot), rng fixe.
        diverged = False
        for slot in range(5000, 5024):
            picks = {}
            for machine in ("myia-po-2025", "myia-po-2026"):
                rng = random.Random(picker.derive_seed(machine, slot))
                order = picker.draw_candidates(self.buckets, picker.DEFAULT_WEIGHTS, rng, 1)
                picks[machine] = order[0][1]["number"]
            if picks["myia-po-2025"] != picks["myia-po-2026"]:
                diverged = True
                break
        self.assertTrue(diverged, "deux lanes n'ont jamais diverge sur 24 creneaux")

    def test_json_output_carries_seed_and_slot(self):
        # Tracabilite #4103 : la sortie rend la graine effective et le creneau
        # pour rejouer un tirage a partir des logs.
        page = [rest_issue(81, ["approved"])]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                no_claims(), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}), \
                mock.patch.object(picker, "current_slot", return_value=424242):
            code, out = run_main(picker, ["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["machine"], "myia-po-2027")
        self.assertEqual(data["slot"], 424242)
        self.assertEqual(data["seed"], picker.derive_seed("myia-po-2027", 424242))

    def test_explicit_seed_overrides_derivation(self):
        # Reproductibilite : --seed N court-circuite machine+creneau (tests).
        page = [rest_issue(82, ["approved"])]
        with mock.patch("subprocess.run", side_effect=[rest_page(page), rest_page([])]), \
                no_claims(), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}), \
                mock.patch.object(picker, "current_slot", return_value=424242):
            code, out = run_main(picker, ["--json", "--seed", "99"])
        data = json.loads(out)
        self.assertEqual(data["seed"], 99)


class CitedByOpenPrSkipRules(unittest.TestCase):
    """Decision ai-01 du 25/10 : une issue deja portee par une PR ouverte est ecartee.

    Mesure fondatrice : le 25/10, la lane po-2025 a pose un [CLAIMED] sur #4348
    alors que la PR #4350 le livrait deja (titre `fix(monitoring,#4348): ...`).

    Deux formes de citation comptent, et seulement deux : le numero dans le
    TITRE de la PR, ou une reference de FERMETURE explicite dans son corps.
    Une mention nue de corps ne compte pas - forme large mesuree sur le pool
    reel : elle ecartait #3962 et #2428, cites par le bump #4353 dans sa liste
    de commits, sans que ce bump les livre.
    """

    def _pick_with(self, page, prs, top="2", seed="11"):
        """Un seul depot alimente : issues de `page`, PRs ouvertes de `prs`."""
        r1 = rest_page(list(page) + list(prs))
        with mock.patch("subprocess.run", side_effect=[r1, rest_page([])]), \
                no_claims(), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            return run_main(picker, ["--json", "--top", top, "--seed", seed])

    def _skip(self, issue_number, prs, urn="grain"):
        """(skip, reason) pour une issue du depot 1 face aux PRs donnees.

        no_claims() obligatoire : un candidat NON ecarte par la citation
        poursuit jusqu'au verrou de claim (fetch_issue -> gh). Sans ce mock,
        le test touche le gh reel — rouge en CI sans GH_TOKEN (mesure 25/10).
        """
        item = picker.normalize_rest_item(rest_issue(issue_number, ["bug"]), REPOS[0])
        cited = picker.cited_issues_by_open_prs(
            [picker.normalize_rest_item(pr, REPOS[0]) for pr in prs]
        )
        with no_claims():
            return picker.check_candidate(
                urn, item, "myia-po-2027", "myia-po-2027:roo-extensions", cited
            )

    def test_issue_cited_in_pr_title_is_skipped_with_named_reason(self):
        # 4348 (le cas reel) est cite par le titre de la PR 4350 : ecarte, avec
        # la PR nommee dans la raison (ecart auditable, pas un silence).
        skip, reason = self._skip(
            4348, [rest_pr(4350, title="fix(monitoring,#4348): price 5-5 ids")]
        )
        self.assertTrue(skip)
        self.assertEqual(reason, "cited by open PR #4350")

    def test_closing_reference_in_pr_body_is_skipped(self):
        # `Closes #N` dans le corps est une promesse de livraison : meme
        # traitement que la citation en titre.
        skip, reason = self._skip(
            4348,
            [rest_pr(4350, title="fix(monitoring): unpriced ids",
                     body="Fixes the report.\n\nCloses #4348")],
        )
        self.assertTrue(skip)
        self.assertEqual(reason, "cited by open PR #4350")

    def test_uncited_issue_is_free(self):
        # Contre-epreuve : sans citation, aucun ecart (mutation du garde).
        skip, reason = self._skip(4349, [rest_pr(4350, title="fix(#4348): x")])
        self.assertFalse(skip)
        self.assertEqual(reason, "")

    def test_bare_body_mention_does_not_skip(self):
        # Le bump #4353 cite #3962 et #2428 dans sa liste de commits sans les
        # livrer : une mention nue ne doit PAS ecarter un grain actionnable.
        page = [rest_issue(3962, ["bug"])]
        prs = [rest_pr(4353, title="chore(submod): bump (#4352 search repair)",
                       body="cites #3962 and #2428 among merged commits")]
        _code, out = self._pick_with(page, prs, top="1")
        data = json.loads(out)
        self.assertEqual(data["verdict"], "PICK")
        self.assertEqual(data["pick"]["number"], 3962)

    def test_title_citation_needs_a_word_boundary(self):
        # `#435` ne doit pas ecarter `#4352` (piege du pre-claim #3407).
        page = [rest_issue(4352, ["bug"])]
        prs = [rest_pr(4353, title="chore(submod): bump (#435 search repair)")]
        _code, out = self._pick_with(page, prs, top="1")
        data = json.loads(out)
        self.assertEqual(data["pick"]["number"], 4352)

    def test_a_cross_repo_citation_skips_the_homonym_issue_too(self):
        # RENVERSEMENT assume du scoping same-repo de #4356 (fb5a04bf), qui
        # visait le "zero faux positif" sur les numeros homonymes (#608 existe
        # des deux cotes) : la convention de titres des PRs submodule porte le
        # numero de l'issue PARENT (fix(rsm,#4823), feat(sk-agent,#4814)) et
        # l'exclusion same-repo rendait ces grains parent "sans claim" en
        # permanence - mesures po-2027 19-20/11 : #4814 servie alors que
        # ms#1798 la portait, #4824 servie alors que ms#1805 la portait.
        # Le numero seul ecarte maintenant, comme la garde anti-double-claim
        # du skill executor (match par numero dans les DEUX depots, puis
        # relecture du corps au survivant) ; le cas homonyme #608 devient une
        # sur-exclusion ASSUMEE : le cout est un skip + relecture, jamais un
        # double-claim (l'inverse coute le travail entier).
        # Ici la PR est collectee sur le depot 2, l'issue sur le depot 1.
        issue_page = rest_page([rest_issue(4348, ["bug"])])
        pr_page = rest_page([rest_pr(4400, title="fix(#4348): other repo")])
        with mock.patch("subprocess.run", side_effect=[issue_page, pr_page]), \
                no_claims(), \
                mock.patch.dict(os.environ, {"COMPUTERNAME": "MYIA-PO-2027"}):
            code, out = run_main(picker, ["--json", "--top", "1", "--seed", "11"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        # L'issue du depot 1 est ecartee : plus de pick sur 4348.
        self.assertNotEqual((data["pick"] or {}).get("number"), 4348)
        cited = [c for c in data["candidates"] if c["number"] == 4348]
        self.assertTrue(cited and cited[0]["skipped"])
        self.assertEqual(cited[0]["reason"], "cited by open PR #4400")
        # et si l'urne delivered sert un candidat, il est ecarte comme PR
        # (contrat c.309) - jamais pour une citation, jamais libre.
        self.assertTrue(all("open PR" in (c["reason"] or "")
                            for c in data["candidates"] if c["urn"] == "delivered"))

    def test_delivered_urn_skips_a_pr_even_when_it_cites_its_own_issue(self):
        # Une PR reste une PR : le motif d'ecart est sa nature, et la regle
        # court-circuite la lecture des citations (contrat c.309). Avant, une
        # PR qui citait sa propre issue restait « libre » - c'est la forme qui
        # a fait poser un claim sur une PR prise pour un grain (ms#1538).
        prs = [rest_pr(4350, title="fix(monitoring,#4348): price 5-5 ids")]
        code, out = self._pick_with([], prs, top="1")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "ALL_CLAIMED")
        self.assertIsNone(data["pick"])
        self.assertTrue(data["candidates"][0]["skipped"])
        self.assertIn("open PR", data["candidates"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
