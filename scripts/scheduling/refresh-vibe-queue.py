#!/usr/bin/env python3
"""Rebuild the Vibe grain queue from fresh detector scans (#15719, #16472, #13410).

Multi-contrat depuis #16472 (GO ai-01 17/09, mandat user « résoudre
définitivement le pb d'approvisionnement ») : la file est l'union des grains
de chaque contrat actif — un détecteur épuisé n'assèche plus la lane.

#13410 (densité pédagogique, dispatch ai-01 18/09 02:02Z) casse le moule
« findings » : son unité est LE NOTEBOOK SOUS LE SEUIL (1200 chars de prose
par cellule code), pas un finding dénombrable. Le contrat porte donc sa
propre règle de taille (`floor`/`max_files` par entrée CONTRACTS) : grain =
1-2 notebooks, conforme au 1,67 fichier/PR mesuré sur les 61 PRs ouvertes.

`outputs/vibe/feeder-queue.json` is a gitignored runtime file consumed by the
Vibe-Feeder schtask, one grain per fire. Its grains were scoped by hand from a
PARTIAL inventory: the header declared 65 files / 83 findings while a full scan
of the same base measures 179 findings / 2098 files. Whole domains were
therefore under-scoped — `Probas` carried 4 findings in the queue's inventory
and 28 in the fresh one — and the fournee floor (>=10 confirmed findings per
PR) was unreachable for the grains as scoped.

This organ re-measures instead of trusting a stored list:

  1. scan the fresh base with `scan_md_table_syntax.py --json`;
  2. subtract every file already held by any OPEN PR
     (deconfliction — a grain must not re-fix what a review is looking at);
  3. group the free findings into contract-sized grains: one domain,
     >= FLOOR findings, <= MAX_FILES files;
  4. keep grains that already carry work and are NOT yet delivered, then
     rewrite the queue and keep the previous one as `.bak`.

The scan is the expensive step and it costs ~45 s on the full corpus, so
re-measuring every time is cheap enough to be the default: the queue stops
being a document that rots and becomes a view over the current tree.

`--famine` (mandat vibe-burn, 16/10) est un levier DE LANE, pas le regime
automatique : en famine prouvee (file vide, mandat sous sa metrique), le
residu libre sous plancher qui tient dans max_files devient un grain voie
legere (`FAMINE_BIN`, marque "famine": true + note payload) plutot que du
carburant laisse au WARN. Le feeder appelle l'organe SANS ce flag.

`--print-conflicts` (17/10) exporte le conflict set POUR un semis voie legere
hors CONTRATS (ex. #19241) : le semis du 16/10 listait les PRs tenues A LA
MAIN et a duplique #21032 (g1 : 1 run paye sur du deja tenu). Le mode
imprime held/claims/branches en JSON et sort AVANT le scan, sans toucher la
file ; l'union contrats actifs + numeros explicites est balayee d'office,
pour que le semis n'aie pas a reconstituer la liste -- la soustraction se
prend par export, jamais par liste ecrite a la main.
"""

import argparse
import collections
import io
import json
import ntpath
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone


def parse_queue(text):
    """Parse queue text, refusing anything but an object holding a list of grain objects."""
    loaded = json.loads(text)
    if (not isinstance(loaded, dict) or not isinstance(loaded.get("grains"), list)
            or any(not isinstance(g, dict) for g in loaded["grains"])):
        raise ValueError("Invalid queue: expected an object containing a list of grain objects")
    return loaded


def load_queue(queue_path):
    """Require a readable queue: reservations cannot be safely reconstructed empty."""
    with io.open(queue_path, encoding="utf-8") as fh:
        return parse_queue(fh.read())


def load_queue_snapshot(queue_path):
    """Load the queue and keep the exact text parsed, None on a fresh seat.

    Publication compares the queue to this text (#4946): a writer that
    published during the scan -- the feeder consuming a grain -- changed it,
    and republishing the view loaded here would bring its grain back.
    """
    if not os.path.exists(queue_path):
        return load_or_bootstrap_queue(queue_path), None
    with io.open(queue_path, encoding="utf-8", newline="") as fh:
        seen = fh.read()
    return parse_queue(seen), seen


def load_or_bootstrap_queue(queue_path):
    """Start empty only on a fresh seat: neither the queue nor its .bak exists.

    No file and no backup means no reservation can be lost, so an empty start
    is legitimate (behaviour of main before the fail-closed loader). A queue
    absent beside a .bak is a lost queue, not a fresh seat: refuse, like an
    empty or invalid queue (load_queue).
    """
    if not os.path.exists(queue_path):
        if os.path.exists(queue_path + ".bak"):
            raise FileNotFoundError(
                "Queue absent beside its .bak: %s -- refusing an empty restart "
                "that would drop the backed-up reservations" % queue_path)
        return {"grains": []}
    return load_queue(queue_path)


def publish_text(path, text):
    """Replace a file only once the complete new content is on disk."""
    fd, temp_path = tempfile.mkstemp(prefix=os.path.basename(path) + ".",
                                     suffix=".tmp", dir=os.path.dirname(path))
    try:
        with io.open(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(temp_path, path)
    finally:
        active_error = sys.exc_info()[0] is not None
        if os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError as exc:
                if not active_error:
                    raise
                print("WARN: nettoyage du temporaire echoue: %s" % exc, file=sys.stderr)


def preserve_previous(queue_path, previous):
    """Rotate the previous content into .bak, never erasing a good backup.

    A blank previous file carries no information: copying it over .bak would
    destroy the last known-good queue at the exact moment it is worth the
    most (incident po-2025 26/11 -- 0-byte queue beside a 307 247-byte .bak
    that a naive rotation would have overwritten with nothing).
    """
    try:
        parsed = json.loads(previous)
    except ValueError:
        return False
    if (not isinstance(parsed, dict) or not isinstance(parsed.get("grains"), list)
            or any(not isinstance(g, dict) for g in parsed["grains"])):
        return False
    publish_text(queue_path + ".bak", previous)
    return True


FLOOR = 10          # fournee floor: confirmed findings per grain (contract #15719)
MAX_FILES = 15      # anti-composite cap: files per PR

#: Nom du bin de residu sous plancher accepte en FAMINE (plan(famine=True),
#: mandat vibe-burn / escalade user 16/10). Le plancher est une economie de
#: review, pas une loi : quand l'alternative est zero dispatch, le residu
#: libre devient du carburant voie legere. Le nom porte la provenance pour
#: l'audit (grain "famine": true + note payload). Le regime automatique
#: (feeder) appelle l'organe SANS le flag --famine — c'est un levier de lane,
#: decide sur la metrique du mandat, jamais un comportement par defaut.
FAMINE_BIN = "residu-famine"

#: Note appendee au payload d'un grain famine (apres le bloc targetPath/branch,
#: donc invisible pour payload_paths() qui s'arrete a worktree:).
FAMINE_PAYLOAD_NOTE = (
    "\n\nNOTE FAMINE (mandat vibe-burn) : grain sous plancher accepte en voie legere "
    "parce que la file etait vide. Attendu INCHANGE (0 finding ou NOOP justifie par "
    "cible) ; le relais signalera la provenance famine dans la PR."
)

#: La file vit dans le repoRoot du FEEDER (derive de $PSScriptRoot dans
#: vibe-feeder.ps1), pas dans le cwd de session. Le default historique
#: "outputs/vibe/feeder-queue.json" etait relatif : un run depuis D:/dev/CoursIA
#: ecrivait CoursIA/outputs/vibe/... pendant que le feeder lisait
#: roo-extensions/outputs/vibe/... (near-miss x2, c.150/c.151). Meme ancrage
#: que le feeder : le repo qui porte CE script. --queue explicite prime toujours.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_QUEUE = os.path.join(_REPO_ROOT, "outputs", "vibe", "feeder-queue.json")


PAYLOAD = """[WAKE-VIBE] {gid} (sweep #15719, fournee dimensionnee sur re-scan frais)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Mission : faire passer CHAQUE fichier de targetPath a 0 finding de
`python scripts/notebook_tools/scan_md_table_syntax.py --check <fichier>`,
ou a un NOOP justifie (voir plus bas). Un NOOP justifie est une REUSSITE,
pas un echec de grain.
Recettes par pathologie (n'appliquer que celle detectee sur la ligne visee) :
- ORPHAN_TABLE_ROW : re-declarer le header + separateur REELS avant la ligne pipe orpheline (ne deplacer aucune ligne, ne pas inventer de colonne).
- COL_MISMATCH ou CODE_SPAN_PIPE : echapper le `|` nu en `\\|` dans la cellule -- UNIQUEMENT si la ligne est une vraie rangee de tableau (bloc sous un separateur `|---|`). Dans un code span inline sur une ligne de PROSE, le `|` est deja litteral : ne pas y toucher (FP 5).
- MATH_SPAN_PIPE : remplacer le `|` par `\\mid` (condition / such-that, ex. p(a|s)) ou `\\vert` (valeur absolue). TOUJOURS espacer l'operateur : `a \\mid b`, `\\vert x \\vert`. Ne jamais coller une commande LaTeX a la lettre suivante : elle l'absorbe et la commande devient non definie.
- NO_BLANK_BEFORE / NO_BLANK_AFTER : inserer UNE ligne vide avant / apres la table.

FAUX POSITIFS connus, mesures : (1) span mathematique `$...$` pontant le `|`
separateur de cellules (ex. `Input ($/1M tokens) | Output ($/1M tokens)`) ;
(2) `||` logique JavaScript dans une fence de code ; (3) `|` en prose
(ex. `pi*(y|x)`, navigation `[Precedent](...) | [Suivant](...)`, metadonnees
`**Duree estimee** : ... | **Prerequis** : ...`) ; (4) boites ASCII a traits
verticaux, manifests et archives ; (5) `|` dans un code span inline sur des
lignes de PROSE consecutives, lues comme un pseudo-tableau -- signature : le
finding porte une ligne SANS AUCUN pipe (ex. `**Objectif** -- ...`). Ces cas
NE SONT PAS du travail : ne rien reecrire, les citer en une ligne dans le
rapport et passer.

ATTENTION FP 5 : l'echappement y est une MUTATION, pas un fix. Dans un code
span, l'antislash est LITTERAL et devient visible : `float\\|None` s'affiche
avec l'antislash devant l'etudiant. Mesure les 13-14/09 sur 10e_LLamaSharp --
deux vecteurs distincts de la meme mutation : lignes vides inserees au milieu
d'une phrase, puis echappements de pipes en prose. Le NOOP justifie est la
seule issue correcte pour cette famille.

NOOP JUSTIFIE : fichier INCHANGE, finding cite (pathologie + ligne), motif en
une ligne. C'est une REUSSITE, pas un echec de grain. La liste ci-dessus n'est
pas exhaustive -- c'est le NOOP qui protege, elle ne fait qu'epargner des cycles.

PRIORITE EN CAS DE CONFLIT : si respecter "aucune prose reecrite, aucun mot
change" empeche d'atteindre 0 finding, c'est "aucun mot change" qui GAGNE.

Notebooks : modifier UNIQUEMENT la source markdown des cellules concernees. Cellules code, outputs, execution_count et metadata byte-identiques (aucune re-serialisation generale). Aucune prose reecrite, aucun mot change. Ne jamais couper dans un chemin, lien markdown ou jeton.

INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, toute commande GPU, tout fichier hors targetPath, toute ecriture dans D:/dev/CoursIA (le seul lieu d'ecriture est le worktree ci-dessus).
N'utilise PAS l'outil fs/read_file pour lire/valider (refuse hors sandbox, brule le budget) : Python io.open uniquement.

CHECKPOINT-COMMIT obligatoire, puis rapport : scan avant/apres par fichier (0 attendu), NOOP justifies (fichier + finding + motif), git status, liste des fichiers touches."""


PAYLOAD_HINT = """[WAKE-VIBE] {gid} (sweep #16472, fournee dimensionnee sur re-scan frais)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Mission : faire passer CHAQUE fichier de targetPath a 0 finding de
`python scripts/notebook_tools/scan_md_hierarchy.py <fichier>`
(pathologies HINT-AS-HEADING et HEADING-IN-LIST), ou a un FP documente.
REASSESSMENT OBLIGATOIRE avant tout fix (contrat #16472) : un heading qui est
une VRAIE section intentionnelle (structure pedagogique voulue, ex. un
### Solution : de section d'exercice referencee par la nav) ne se demote PAS —
FP documente dans le rapport (heading + motif). Un finding = une decision
citee, jamais un fix aveugle.
Recettes (convention d'autorite CoursIA, precedents #8647/#8654/#8630) :
- Famille curatoriee (Indices, Etapes, Astuces, Notes, Conseils, Remarques...)
  ou variante parenthese/apostrophe/prefixe long : outil
  `scripts/notebook_tools/demote_md_asides.py` depuis le worktree — demotion
  en callout blockquote : `### Indices` devient `> **Indices :**` (texte
  identique, deux-points attaches au gras).
- HEADING-IN-LIST : `scripts/notebook_tools/fix_hint_headings.py` (couvre
  exactement cette pathologie, invariant round-trip verifie par l'outil).
- Hors liste curatee : demotion MANUELLE au format `> **<texte> :**` — MEME
  transformation, jugement par contenu ; citer before/after dans le rapport.
INTERDITS : renommer le texte, changer de niveau, supprimer du contenu, ajouter
des headings artificiels, remplir le quota avec des fichiers sans defaut.
Proteges anti-regression : cellules `# Solution` / `# Exemple resolu` =
contenu pedagogique protege — au doute, NE PAS traiter, citer en FP douteux.
Markdown-only byte-surgical : cellules code, outputs, execution_count,
metadata et IDs byte-identiques. LF-only, ecriture binaire
json.dumps().encode('utf-8'), JAMAIS nbformat.write, aucun scrubbing d'output.
Rebaseline : `scan_md_hierarchy.py --update-baseline` dans la MEME PR que la
fournee, jamais en avance.
INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, toute commande GPU, tout fichier hors targetPath, toute ecriture dans D:/dev/CoursIA (le seul lieu d'ecriture est le worktree ci-dessus).
N'utilise PAS l'outil fs/read_file pour lire/valider (refuse hors sandbox, brule le budget) : Python io.open uniquement.

CHECKPOINT-COMMIT obligatoire, puis rapport : scan avant/apres par fichier (0 attendu), FPs documentes (heading + motif), before/after des demotions hors liste curatee, git status, liste des fichiers touches."""


PAYLOAD_DENSITY = """[WAKE-VIBE] {gid} (densite #13410, sorties de demonstration sans lecture)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Sorties SANS lecture (id de la cellule de code), mesurees sur la base :
{cells}

Mission : ajouter exactement une LECTURE ANCREE apres chacune de ces cellules, et
RIEN d'autre : ne modifier, deplacer ni supprimer aucune cellule existante. Regles
#17040 : AU PLUS UNE cellule markdown par sortie de code, placee immediatement
apres elle. Le seuil 1200 (`pedagogy_density.py`) est un repere, PAS une cible.

Une lecture ouvre par un titre `### Lecture ...` (le garde de positionnement ne
voit que les titres), puis 1 a 3 phrases en francais : ce que la sortie SIGNIFIE et
ce qu'elle ne permet pas de conclure. Lire le code de la cellule d'abord. Elle ne
recopie pas la sortie.
Lire aussi le markdown qui PRECEDE et qui SUIT la cellule : s'il dit deja ce que
la lecture dirait (memes chiffres ou meme constat, meme sous un titre de
section), ne rien ajouter et le dire dans le rapport : un doublon est pire qu'un
manque.
Chiffres (#13410, regle C.5) : seulement ceux qui ne changeront pas a la
prochaine re-execution ET servent le propos ; jamais version, chemin, temps,
tirage non seede. Ne JAMAIS fabriquer un chiffre.
Cellule d'EXERCICE : ne rien ecrire (detect_solution_leaks reste a 0), meme si
elle est listee ; le dire dans le rapport.

GARDE-FOUX :
- UTF-8 sans repli ASCII ; `source` en forme liste ; nouvelle cellule : `id`
  unique, `metadata` vide.
- `git diff --numstat` : 0 suppression. Un json.dump du fichier entier peut
  reindenter `metadata.coursia` : inserer le texte est plus sur.
- AUCUNE re-execution.
- Auto-controle : `python scripts/notebook_tools/check_split_reading_cells.py
  <fichier>` (0 finding), et `scan_quant_classify.py --notebook <fichier>` avant et
  apres : MACHINE-DEP, ENV-DEP, STOCHASTIQUE jamais en hausse.

INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, GPU, tout fichier hors
targetPath, toute ecriture dans D:/dev/CoursIA. Pas d'outil fs/read_file (refuse
hors sandbox) : Python io.open.

CHECKPOINT-COMMIT obligatoire, puis rapport : lectures ajoutees (id d'ancrage),
numstat, sortie des controles, cellules listees laissees sans lecture et pourquoi."""


PAYLOAD_DENSITY_FLOOR = """[WAKE-VIBE] {gid} (densite #13410, carnet sous le plancher : reecrire les lectures)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Carnet sous le plancher de densite. Le seuil 1200 (`pedagogy_density.py`) est un
diagnostic, PAS une cible. Geste par carnet :
{cells}

Mission : pour chaque cellule markdown qui lit une sortie (le plus souvent titree
`### Lecture`), lire le code ET la sortie de la cellule au-dessus, puis reecrire
la lecture si elle paraphrase la sortie ou reste generale. Une bonne lecture dit,
en 3 a 6 phrases : ce que le resultat signifie pour le probleme pose, par quel
mecanisme du code il arrive, et ce qu'il ne permet PAS de conclure. Garder chaque
fait juste deja present. Une lecture deja solide reste telle quelle (le dire dans
le rapport), comme celle d'une cellule d'initialisation (imports, chargement).
Une lecture a ajouter (ids listes ci-dessus seulement) est une cellule `### Lecture
...` placee immediatement apres sa cellule de code, `id` unique, `metadata` vide ;
si le markdown qui precede ou suit commente deja la sortie, reecrire celui-la.

Verite avant volume : chaque affirmation se verifie dans le code ou la sortie
affichee. Une phrase fausse ou inventee est pire qu'une lecture courte. Aucun
remplissage, aucune phrase qui vaudrait pour n'importe quel carnet.
Avant le commit, relire chaque lecture phrase par phrase contre le code : une
cause (« parce que », « d'ou », « si bien que ») doit se lire dans le code, sinon
enoncer le fait sans cause ; verifier le nom de chaque grandeur (moyenne,
mediane, quantile, ecart-type) et son unite (par assure, par an, par essai).
Chiffres (#13410, regle C.5) : seulement ceux qui ne changeront pas a la
prochaine re-execution ET servent le propos ; jamais version, chemin, temps,
tirage non seede. Une simulation non seedee se lit par sa tendance.
Exercices : ne rien ecrire qui donne une solution (detect_solution_leaks a 0).

GARDE-FOUX :
- Aucune cellule supprimee ni deplacee ; les `id` existants restent identiques ;
  aucune cellule ajoutee hors des ids listes.
- Cellules de code et sorties strictement inchangees ; AUCUNE re-execution.
- Seul le `source` des cellules de lecture change (forme liste, meme indentation
  JSON que le fichier). Verifier avec `git diff` qu'aucune autre ligne ne bouge
  (`metadata` comprise) ; sinon remplacer le texte en place.
- UTF-8 avec accents, sans repli ASCII.
- Auto-controle : `python scripts/notebook_tools/check_split_reading_cells.py
  <fichier>` (0 finding), et `scan_quant_classify.py --notebook <fichier>` avant et
  apres : MACHINE-DEP, ENV-DEP, STOCHASTIQUE jamais en hausse.

INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, GPU, tout fichier hors
targetPath, toute ecriture dans D:/dev/CoursIA. Pas d'outil fs/read_file (refuse
hors sandbox) : Python io.open.

CHECKPOINT-COMMIT obligatoire, puis rapport : pour chaque lecture reecrite, son
id, ce qu'elle disait, ce que la reecriture ajoute ; les lectures ajoutees ; les
lectures laissees et pourquoi ; sortie des controles."""


PAYLOAD_TELLC = """[WAKE-VIBE] {gid} (citations #17712, fournee dimensionnee sur re-scan frais)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Mission : retirer les citations "Tell c." dans CHAQUE fichier de targetPath,
UNIQUEMENT dans un commentaire `#` ou une docstring Python. Toute autre
occurrence est HORS PERIMETRE et reste en place : chaine litterale, regex,
fixture de test (des tests B.0 emploient le motif comme DONNEE — y toucher
changerait ce que le test prouve), prose .md, JSON. Chaque occurrence non
traitable = NOOP JUSTIFIE cite (fichier + ligne + motif) : c'est une REUSSITE,
pas un echec de grain.
Regle editoriale (#17712 point 1, precisee par ai-01 le 08/10) : jamais de
retrait par simple effacement de jeton — la phrase doit rester GRAMMATICALE.
La regle precedente (« supprimer la citation et l'espace surnumeraire, rien
d'autre ») a produit des fragments orphelins mesures : "(cf Tell c.4 strict :
...)" -> "(cf strict : ...)" et "Tell c.1493 strict fondateur nuance -- ..."
-> "strict fondateur nuance -- ...". Quatre cas :
1. Une reference qui PORTE une regle devient le LIEN vers cette regle
   (.claude/rules/... ou docs/...) ou vers l'ISSUE qui la fonde.
2. Une reference DECORATIVE (strict, "**", fondateur) est retiree EN
   REECRIVANT la phrase. Exemple : "(cf Tell c.4 strict : le temoin doit etre
   discriminant)" -> "le temoin doit etre discriminant".
3. Dans un COMMENTAIRE DE WORKFLOW, une provenance "Tell c.16866" devient
   "#16866" quand ce numero est une vraie issue (verifier avant de convertir) :
   la provenance est GARDEE, sous une forme resolvable — jamais effacee.
4. Jamais de fragment orphelin en sortie : ni "(cf strict : ...)" ni "strict
   fondateur nuance --" isoles, ni double espace, ni parenthese vide.
Aucun reformatage, aucune ligne deplacee, aucun import retrie.
Tests OBLIGATOIRES avant commit : `python -m pytest <fichiers de test touches>`
depuis le worktree, vert attendu. Un test ROUGE sur un fichier NON modifie =
echec preexistant : ne PAS modifier ce fichier, le signaler en NOOP dans le
rapport.
INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, toute commande GPU, tout fichier hors targetPath, toute ecriture dans D:/dev/CoursIA (le seul lieu d'ecriture est le worktree ci-dessus).
N'utilise PAS l'outil fs/read_file pour lire/valider (refuse hors sandbox, brule le budget) : Python io.open uniquement.

CHECKPOINT-COMMIT obligatoire, puis rapport : occurrences avant/apres par fichier (git grep -n "Tell c\\." <fichier>), retraits effectues (fichier + ligne), NOOP justifies (fichier + ligne + motif), resultat pytest, git status, liste des fichiers touches.
Livraison (la lane, PAS le worker) : une PR par famille, un claim paths: par PR sur #17712, tag Grain:."""


PAYLOAD_PROSE = """[WAKE-VIBE] {gid} (prose-counts #17636, fournee dimensionnee sur re-scan frais)
baseSha: {base}
targetPath:
{targets}
worktree: {worktree}
branch: {branch}

Mission : faire passer CHAQUE fichier de targetPath a 0 compteur quantitatif en
prose (classe `artifact`), ou a un NOOP justifie.
Commande de mesure -- la SEULE qui fait foi pour cette famille :
  python scripts/notebook_tools/check_prose_quantitative_claims.py --all --class artifact --root MyIA.AI.Notebooks
Le critere de sortie de la famille EST cette mesure, pas un grep sur le body :
le grep litteral ne peut pas tomber a zero honnetement (arbitrage ai-01
14/11, ID 6883579313 ; ruling 23/11, ID 7095384323).

Geste : SUPPRIMER la mesure, GARDER le predicat.
- `(140 lignes, 0 sorry)` -> `(0 sorry)`.
- Ne JAMAIS remettre un total a la main : une PR de README dont la substance
  est une mise a jour de totaux est refusee (revue durcie par #17633).
- Quantite DU DOMAINE (grille, matrice, jeu de donnees : `9 lignes + 9
  colonnes`) = KEEP : elle doit coller a la sortie.
- Recit d'un evenement PASSE (`les 41 357 lignes du clone externe fige au
  commit X`) = PREUVE : on le garde. L'organe voit la FORME, pas le temps du
  recit (angle mort documente de l'organe).
- Traductions robot (README de `translations/`) : la correction se fait dans
  la SOURCE, la traduction est regeneree. Ne pas editer le derive.
NOOP JUSTIFIE : fichier INCHANGE, occurrence citee (texte + ligne), motif en
une ligne. C'est une REUSSITE, pas un echec de grain.

Fichiers `.md` : edition de prose uniquement -- une ligne de compte supprimee au
profit d'une description structurelle ou d'un renvoi au catalogue.
Fichiers `.ipynb` : UNIQUEMENT la source markdown des cellules concernees.
Cellules code, outputs, execution_count, metadata et IDs byte-identiques
(aucune re-serialisation generale). LF-only, ecriture binaire
json.dumps().encode('utf-8'), JAMAIS nbformat.write, aucun scrubbing d'output.
Aucune re-execution n'est due (modification markdown seule) -- donc INTERDITE :
ne touche a aucune cellule de code, ne re-execute rien.

Verification OBLIGATOIRE avant le checkpoint :
  python scripts/notebook_tools/check_prose_quantitative_claims.py --diff origin/main...HEAD --strict
rc 0 attendu. Un rc 1 sur les lignes AJOUTEES est bloquant : la PR ne part
pas. Le ratchet ne juge que les lignes ajoutees -- le stock ne rougit personne,
seule une PR qui rouvre la veine rougit (mesure 27/11, ID 7228421348).
Un vert trompeur (BLOCK_ADDED : bloc reecrit frais ou absent) doit etre CLASSE
explicitement dans le rapport, pas seulement affiche.

INTERDIT : push, PR, gh, catalogue, Lean/lake, backtest, toute commande GPU, tout fichier hors targetPath, toute ecriture dans D:/dev/CoursIA (le seul lieu d'ecriture est le worktree ci-dessus).
N'utilise PAS l'outil fs/read_file pour lire/valider (refuse hors sandbox, brule le budget) : Python io.open uniquement.

CHECKPOINT-COMMIT obligatoire, puis rapport : mesure avant/apres par fichier (0 attendu), NOOP justifies (fichier + occurrence + motif), rc du garde `--strict`, git status, liste des fichiers touches."""


def sh(cmd, cwd=None, check=True):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        raise SystemExit("commande echouee: %s\n%s%s" % (" ".join(cmd), r.stdout, r.stderr))
    return r.stdout


def n_findings(chunk):
    return sum(len(f) for f in chunk.values())


def fresh_base(repo, base):
    sh(["git", "-C", repo, "fetch", "origin", "main"], check=False)
    return sh(["git", "-C", repo, "rev-parse", base]).strip()


def ensure_scan_wt(repo, base, path):
    out = sh(["git", "-C", repo, "worktree", "list"])
    known = {os.path.normcase(os.path.normpath(l.split()[0]))
             for l in out.splitlines() if l.strip()}
    target = os.path.normcase(os.path.normpath(path))
    if target in known:
        sh(["git", "-C", path, "checkout", "--detach", base])
    else:
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        sh(["git", "-C", repo, "worktree", "add", "--detach", path, base])
    return path


def scan_md_table(wt):
    script = os.path.join(wt, "scripts", "notebook_tools", "scan_md_table_syntax.py")
    if not os.path.isfile(script):
        raise SystemExit("detecteur absent: %s" % script)
    data = json.loads(sh([sys.executable, script, "--json", "MyIA.AI.Notebooks"], cwd=wt))
    return {e["path"].replace("\\", "/"): e["findings"]
            for e in (data.get("files") or []) if e.get("findings")}


#: Codes reellement traites par le contrat #16472. Les familles H1 (MULTI-H1,
#: H1-DEEP) sont exclues a dessein : hygiene H1 mecanique, pas du travail Vibe
#: (mesure ai-01 18/09). Pin explicite plutot que [A-Z-]+ : la regex generale
#: avalait EN SILENCE les codes a chiffre — 6 notebooks flagges restaient sans
#: aucune ligne resolue, angle mort mesure 18/09 (95 flagges / 89 resolus).
HIERARCHY_CONTRACTED = ("HINT-AS-HEADING", "HEADING-IN-LIST")
HIERARCHY_FINDING = re.compile(
    r"^\s+\[(%s)\] cell (\d+)\s+L(\d+)\s+(.*)$" % "|".join(HIERARCHY_CONTRACTED))
#: Toute ligne finding du census, contrat ou non — sert uniquement a rendre
#: visible (WARN) le tally des exclusions au lieu de l'avaler en silence.
HIERARCHY_ANY_FINDING = re.compile(r"^\s+\[([A-Z0-9-]+)\] cell \d+\s+L\d+")


def parse_hierarchy_census(text):
    """{path: [finding, ...]} from scan_md_hierarchy census output (no --json mode).

    Format mesure (CRLF inclus) :
        ## MyIA.AI.Notebooks/.../SL-7.ipynb
          [HINT-AS-HEADING] cell 34  L4  Pistes pedagogiques
        === 100/1317 notebooks flagged ===
    """
    found, path = {}, None
    for line in (text or "").splitlines():
        line = line.rstrip("\r")
        if line.startswith("## "):
            path = line[3:].strip().replace("\\", "/")
            found.setdefault(path, [])
        elif path is not None:
            m = HIERARCHY_FINDING.match(line)
            if m:
                found[path].append("[%s] cell %s L%s %s" % m.groups())
    return {p: f for p, f in found.items() if f}


def scan_md_hierarchy(wt):
    script = os.path.join(wt, "scripts", "notebook_tools", "scan_md_hierarchy.py")
    if not os.path.isfile(script):
        raise SystemExit("detecteur absent: %s" % script)
    text = sh([sys.executable, script, "MyIA.AI.Notebooks"], cwd=wt)
    excluded = len(HIERARCHY_ANY_FINDING.findall(text)) - len(HIERARCHY_FINDING.findall(text))
    if excluded:
        print("#16472: %d findings hors contrat (MULTI-H1/H1-DEEP) ignores — "
              "hygiene H1 mecanique, pas du travail Vibe" % excluded)
    return parse_hierarchy_census(text)


def _repo_relative(path, wt):
    """Le scanner densite joint son repo_root absolu (rev-parse) aux chemins :
    ramener au repo-relatif que deconfliction et groupement attendent."""
    rel = path.replace("\\", "/")
    prefix = wt.replace("\\", "/").rstrip("/") + "/"
    if rel.lower().startswith(prefix.lower()):
        rel = rel[len(prefix):]
    return rel


#: Sortie qui ne decrit que l'environnement : une lecture n'y serait que remplissage.
_ENV_OUTPUT = re.compile(r"\s*(\.NET \d|Python \d|rustc \d|Lean \(version)")
_TIMING = re.compile(r"\d\s*(ms|s|min)\b")
_EXERCISE_CODE = re.compile(r"(?im)^\s*(#|//|--)\s*(exercice|exercise)|\bTODO\b")
_COMMENT = re.compile(r"(?s)<!--.*?-->")
#: Ligne qui ouvre une cellule sans rien lire : filet horizontal, image, ancre.
_DECOR = re.compile(r"\s*(?:([-*_])(?:[ \t]*\1){2,}|!\[[^\]]*\]\([^)]*\)"
                    r"|<img\b[^>]*>|<a\b[^>]*>\s*</a>)\s*$")
_LETTER = re.compile(r"[^\W\d_]")
_PROGRESS = re.compile(r"\d+%\|")
_IMPORTS = re.compile(r"(?m)^\s*(import|from|using|open|#r)\s")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_REFERS = re.compile(r"(?i)\b(sortie|lecture|tableau|figure|graphique|courbe|histogramme|barres|affich|imprim)")
#: Message de mise en place (« organe charge depuis ... », « Estimateurs prets : »).
_READY = re.compile(r"(?i)^.{0,80}?\b(charg[eé]e?s? depuis|pr[eê]te?s?\s*:|initialis[eé]e?s?\b)")


def _first_line(cell):
    return "".join(cell.get("source") or "").lstrip().split("\n", 1)[0]


def _numbers(text):
    """Nombres assez distinctifs (decimaux ou >= 3 chiffres), virgule ramenee au point."""
    return {n.replace(",", ".") for n in _NUMBER.findall(text)
            if "," in n or "." in n or len(n) >= 3}


def _prose_lines(cell):
    """Les lignes d'une cellule markdown, commentaires HTML et decor (filet,
    image, ancre) otes : en tete de cellule, ils masquaient le titre qui suit."""
    body = _COMMENT.sub("", "".join(cell.get("source") or ""))
    return [line.strip() for line in body.splitlines()
            if line.strip() and not _DECOR.match(line)]


def _reads(markdown, output):
    """La cellule markdown qui suit lit-elle deja la sortie ? Les carnets ouvrent
    souvent leur lecture par un titre de section (« ## 4. Confronter les
    coefficients ») : un tel titre vaut lecture si le texte reprend deux nombres
    de la sortie ou la designe au debut. Une cellule sans une lettre ne lit rien."""
    lines = _prose_lines(markdown)
    body = "\n".join(lines)
    if not _LETTER.search(body) or "xercice" in lines[0]:
        return False
    if not re.match(r"#{1,2} ", lines[0]):
        return True
    return len(_numbers(body) & _numbers(output)) >= 2 or bool(_REFERS.search(body[:400]))


def _cell_output(cell):
    """(texte, riche) des sorties commitees ; une erreur ne se lit pas, et le
    flux stderr (avertissements, barres de progression) n'est pas un resultat."""
    texts, rich = [], False
    for out in cell.get("outputs") or []:
        if out.get("output_type") == "error":
            return "", False
        if out.get("name") == "stderr":
            continue
        data = out.get("data") or {}
        if (any(k.startswith("image/") for k in data)
                or "<table" in "".join(data.get("text/html") or "")):
            rich = True
        text = out.get("text") or data.get("text/plain") or ""
        texts.append("".join(text))
    return "".join(texts), rich


def uncovered_outputs(nb):
    """Ids des cellules de code de DEMONSTRATION dont la sortie n'a aucune lecture.

    Ecarte les exercices (marqueur dans le code, ou titre « Exercice » juste
    avant), les sorties d'erreur, d'environnement, de chronometrage seul, de
    mise en place (courtes, ou courtes d'une cellule d'imports), et les cellules
    suivies d'une autre cellule de code (la lecture d'une serie va apres la
    derniere). La lecture est la cellule markdown qui suit, voir `_reads`.
    """
    cells = nb.get("cells") or []
    found = []
    for i, cell in enumerate(cells):
        if cell.get("cell_type") != "code" or not cell.get("outputs"):
            continue
        after = cells[i + 1] if i + 1 < len(cells) else {}
        if after.get("cell_type") == "code":
            continue
        text, rich = _cell_output(cell)
        if after.get("cell_type") == "markdown" and _reads(after, text):
            continue
        source = "".join(cell.get("source") or "")
        if _EXERCISE_CODE.search(source):
            continue
        statements = [line for line in source.splitlines()
                      if line.strip() and not line.lstrip().startswith(("#", "//", "--"))]
        if statements and all(_IMPORTS.match(line) for line in statements):
            continue
        before = cells[i - 1] if i else {}
        if before.get("cell_type") == "markdown":
            head = _first_line(before)
            if head.startswith("#") and "xercice" in head:
                continue
        if not rich:
            lines = [line for line in text.splitlines()
                     if line.strip() and not _PROGRESS.search(line)]
            body = "\n".join(lines).strip()
            short = len(lines) <= 2 and len(body) < 200
            if (len(body) < 80 or _ENV_OUTPUT.match(body)
                    or (len(lines) <= 3 and _READY.match(body))
                    or (short and (_TIMING.search(body) or _IMPORTS.search(source)))):
                continue
        found.append(cell.get("id") or "#%d" % i)
    return found


#: Prefixe de finding d'un carnet sous le plancher de densite (#13410).
FLOOR_MARK = "sous-plancher "


def scan_pedagogy_density(wt):
    """{path: [unite]} ou l'unite du contrat #13410 est le NOTEBOOK : sous le
    plancher de densite (finding prefixe FLOOR_MARK, meme sans sortie a lire),
    ou portant au moins une sortie sans lecture. La population jugee est tout ce
    que pedagogy_density.py juge (below_threshold + ok, exemptions deja
    soustraites). Le corps de l'Epic demande les carnets sous le plancher d'une
    sous-serie, lectures faibles reecrites (« une sortie a une lecture ») : ne
    viser que les sorties sans lecture laissait hors file, le 25/12, les carnets
    sous 1200 dont chaque sortie a deja une lecture courte (Actuariat C#). Les ids
    des sorties a lire suivent « sans-lecture= » et partent dans le message du
    worker.
    Sans normalisation, la deconfliction ne soustrait RIEN et le groupement
    met toute la file dans la famille "dev" — mesure 18/09 sur le dry-run
    (333 libres, 0 soustrait).
    """
    script = os.path.join(wt, "scripts", "notebook_tools", "pedagogy_density.py")
    if not os.path.isfile(script):
        raise SystemExit("detecteur absent: %s" % script)
    data = json.loads(sh([sys.executable, script, "--json"], cwd=wt))
    below = data.get("below_threshold") or []
    judged = below + (data.get("ok") or [])
    low = {_repo_relative(v["path"], wt) for v in below}
    found = {}
    for v in judged:
        path = _repo_relative(v["path"], wt)
        with open(os.path.join(wt, path), encoding="utf-8-sig") as fh:
            ids = uncovered_outputs(json.load(fh))
        if ids or path in low:
            found[path] = ["%sdensity=%s/%s cellules=%s sans-lecture=%s"
                           % (FLOOR_MARK if path in low else "",
                              v.get("density"), v.get("threshold"),
                              v.get("code_cells"), ",".join(ids))]
    print("#13410: %d carnets juges, %d sous le plancher, %d retenus"
          % (len(judged), len(low), len(found)))
    return found


def uncovered_lines(chunk):
    """Une ligne « * carnet : ids » par cible, apres le bloc targetPath (les
    lecteurs de cibles s'arretent a `worktree:`)."""
    return "\n".join(
        "* %s : %s" % (path.rsplit("/", 1)[-1],
                       findings[0].split("sans-lecture=", 1)[1].replace(",", ", "))
        for path, findings in sorted(chunk.items())
        if findings and "sans-lecture=" in findings[0])


def floor_lines(chunk, pinned):
    """Le geste par carnet sous le plancher : reecrire, et ajouter seulement aux
    sorties sans lecture d'un carnet non epingle (un insert decale les indices
    d'une spec rust_conformance)."""
    lines = []
    for path, findings in sorted(chunk.items()):
        name = path.rsplit("/", 1)[-1]
        ids = findings[0].split("sans-lecture=", 1)[1]
        if path in pinned:
            lines.append("* %s : reecriture seule, AUCUNE cellule ajoutee "
                         "(carnet epingle par une spec)" % name)
        elif ids:
            lines.append("* %s : reecriture, et une lecture a ajouter apres : %s"
                         % (name, ids.replace(",", ", ")))
        else:
            lines.append("* %s : reecriture seule, aucune cellule ajoutee" % name)
    return "\n".join(lines)


def tellc_family(path):
    """Famille du contrat #17712 : une PR par famille (modalites ai-01 26/09).

    Les quatre familles nommees : notebook_tools, tests, organes B.0/CI, QC.
    Le reste — fichiers de support .py/.md parsemes sous MyIA.AI.Notebooks/
    (hors .ipynb, donc dans le perimetre du GO) — forme la famille
    notebooks-support : meme geste editorial, meme PR.
    Chemins mesures sur main 55e867960d : le QC vit sous
    MyIA.AI.Notebooks/QuantConnect/ (pas sous un bare QuantConnect/), et
    fast_lane_registry.py est un organe scripts/ci/.
    """
    if path.startswith("scripts/notebook_tools/"):
        return "notebook_tools"
    if path.startswith(("scripts/tests/", "tests/")):
        return "tests"
    if path.startswith(("scripts/ci/", "scripts/fallacy_detection/")) \
            or path in ("scripts/check_unaddressed_nits.py",
                        "scripts/livecoding_video_pipeline.py"):
        return "b0-ci-organs"
    if path.startswith("MyIA.AI.Notebooks/QuantConnect/"):
        return "qc"
    return "notebooks-support"


def scan_tellc_citations(wt):
    """{path: [L<n> <ligne>]} pour les citations "Tell c." du contrat #17712.

    Perimetre du GO ai-01 26/09 : TOUT hors .ipynb, hors docs/, hors .claude/
    (la tranche notebooks .ipynb est tenue par po-2025:CoursIA, #17881).
    Les fichiers de WORKFLOW restent DANS le perimetre (arbitrage ai-01 08/10,
    point 3) : leur provenance n'est pas effacee mais convertie en forme
    resolvable ("Tell c.16866" -> "#16866" quand le numero est une vraie
    issue). Le payload du contrat porte cette regle ; le scanner, lui, ne
    prejuge pas de l'actionabilite : une occurrence en chaine litterale, regex
    ou fixture reste un finding — c'est le payload qui en fait un NOOP
    justifie, la decision restant citee par fichier.
    """
    out = sh(["git", "-C", wt, "grep", "-n", "-E", r"Tell c\."], check=False)
    found = collections.defaultdict(list)
    for line in out.splitlines():
        parts = line.split(":", 2)
        if len(parts) < 3:
            continue
        path = parts[0].replace("\\", "/")
        if path.endswith(".ipynb") or path.startswith(("docs/", ".claude/")):
            continue
        found[path].append("L%s %s" % (parts[1], parts[2].strip()))
    return dict(found)


#: Ligne de finding de l'organe prose-counts, format mesure 03/12 :
#:   `  <chemin>  (<n>)  <apercu>` — deux espaces avant et apres `(<n>)`.
#: UNE ligne par fichier : `<n>` est le nombre de compteurs du fichier et
#: `<apercu>` le PREMIER seulement (verifie sur main 120aaf5d7a : somme des
#: <n> = 535 = le total de l'en-tete, 208 chemins distincts, aucun doublon).
PROSE_COUNT_LINE = re.compile(r"^  (\S.*?)  \((\d+)\)  (.*)$")

#: Marqueur de FIN du bloc findings de l'organe : ce qui suit est le rapport
#: d'exemptions (meme forme de ligne, `  <chemin>  (<n>)  <motif>`), qui n'est
#: PAS du stock — lire au-dela semerait des fichiers deja exemptes.
PROSE_COUNT_END = "Les donnees quantitatives"

#: Carnets laisses hors du perimetre de CE scanner : la tranche `.ipynb` est
#: tenue par po-2025:CoursIA (#17881, convention reprise par le contrat #17712)
#: et le fil #17636 porte un claim actif de cette lane (29/11, ID 7263776821).
#: Une occurrence de prose y est du meme geste, mais l'editer croiserait une
#: tranche tenue par un autre siege : lever ce filtre est une decision de
#: perimetre (arbitrage ai-01), pas un defaut de scanner.
PROSE_COUNT_SKIP_SUFFIXES = (".ipynb",)


def parse_prose_counts(text):
    """{path: [resume]} depuis la sortie `--all` de l'organe prose-counts.

    UNE entree par FICHIER (le plan compte `len(findings)`) : le resume porte
    le nombre de compteurs du fichier — lu sur `<n>`, jamais sur le nombre de
    lignes — et son premier apercu. Compter les occurrences comme findings
    ferait dependre `floor` du nombre de compteurs par fichier (mesure 03/12 :
    1 a 42 par fichier) — le plancher du contrat doit dire "autant de FICHIERS
    dans une PR", pas "autant d'occurrences".
    """
    counts, apercu = {}, {}
    for line in (text or "").splitlines():
        if line.startswith(PROSE_COUNT_END):
            break
        m = PROSE_COUNT_LINE.match(line.rstrip("\r"))
        if not m:
            continue
        path = m.group(1).replace("\\", "/")
        counts[path] = counts.get(path, 0) + int(m.group(2))
        apercu.setdefault(path, m.group(3).strip())
    return {p: ["%d compteur(s): %s" % (counts[p], apercu[p])] for p in counts}


def scan_prose_counts(wt):
    """{path: [resume]} pour le contrat #17636 (compteurs quantitatifs en prose).

    L'organe `check_prose_quantitative_claims.py` est la source de verite de la
    famille : son critere de sortie EST sa mesure (arbitrage ai-01 14/11,
    ID 6883579313) — pas le grep du body, qui ne peut pas tomber a zero tel
    qu'il est ecrit (ruling 23/11, ID 7095384323). Il n'examine QUE la prose
    markdown (une cellule code qui compte et affiche est la bonne facon de
    porter un chiffre) : les findings sont donc markdown-only par construction,
    et le geste n'impose aucune re-execution de carnet.

    STOCK MESURE (main 120aaf5d7a, 03/12) : 535 compteurs / 208 fichiers, dont
    123 carnets `.ipynb` (tranche tenue par po-2025:CoursIA) et 85 `.md` — le
    plan des `.md` donne 14 grains (floor 4 / max_files 8), tous les 85
    fichiers couverts. Un stock de 2 212 / 606 circule sur une base plus
    ancienne (mesure 23/11) : ne pas le citer comme etat courant.
    """
    script = os.path.join(wt, "scripts", "notebook_tools",
                          "check_prose_quantitative_claims.py")
    if not os.path.isfile(script):
        raise SystemExit("detecteur absent: %s" % script)
    text = sh([sys.executable, script, "--all", "--class", "artifact",
               "--root", "MyIA.AI.Notebooks"], cwd=wt)
    found = parse_prose_counts(text)
    skipped = sum(1 for p in found if p.endswith(PROSE_COUNT_SKIP_SUFFIXES))
    if skipped:
        print("#17636: %d fichier(s) .ipynb laisses a la tranche carnets "
              "(po-2025:CoursIA, #17881)" % skipped)
    return {p: f for p, f in found.items()
            if not p.endswith(PROSE_COUNT_SKIP_SUFFIXES)}


def density_directory(path):
    """Keep density grains within a directory; delivery still groups by subseries."""
    directory = path.rsplit("/", 1)[0]
    prefix = "MyIA.AI.Notebooks/"
    return directory[len(prefix):] if directory.startswith(prefix) else directory


# Un contrat = un detecteur, son payload de mission et son axe de regroupement
# (index du segment de chemin qui definit le domaine/famille d'une fournee).
# 15719 : md-table, domaine = parts[1] (GenAI, QuantConnect...) ;
# 16472 : hierarchie markdown, famille = parts[2] (Audio, Image...) — le
# contrat exige "une famille/serie par fournee" ;
# 13410 : densite pedagogique, regroupement par dossier pour eviter les
# grains composites ; 1-2 notebooks par grain, sans garantir qu'un dossier
# constitue une sous-serie complete ni qu'un grain constitue une PR ;
# 17712 : citations "Tell c." hors .ipynb/docs/.claude — l'axe n'est PAS un
# segment de chemin mais une famille metier (family_fn) : une PR par famille
# (modalites ai-01 26/09), floor=1 car la famille est l'unite, comme le
# notebook l'est pour #13410.
CONTRACTS = {
    # `branch_prefix` : le prefixe `wt/vibe-` identifie la famille densite
    # #13410 (branches historiques de la campagne). Il etait lu par l'organe
    # de merge CoursIA (`FROZEN_BRANCH_PREFIXES` dans
    # `scripts/coordination/frozen_campaigns.py`, importe par `merge_ready.py`)
    # tant que la campagne etait gelee : tout `wt/vibe-*` etait range dans la
    # famille #13410 quelle que soit son issue reelle. La campagne a rouvert
    # le 2026-10-07 (FROZEN_BRANCH_PREFIXES vide cote CoursIA) : le prefixe
    # n'est plus une semantique de gel, il reste l'identifiant de famille des
    # grains densite. Un grain non-densite nomme `wt/vibe-*` reste a eviter
    # (mesure 25/09 : grain #16472 g2 parti sur `wt/vibe-g2-residu-petits-domaines`) ;
    # seul #13410, qui EST la famille densite, garde `wt/vibe-`.
    15719: {"scan": scan_md_table, "payload": PAYLOAD, "group": 1,
            "branch_prefix": "wt/mistral-table-"},
    16472: {"scan": scan_md_hierarchy, "payload": PAYLOAD_HINT, "group": 2,
            "branch_prefix": "wt/mistral-hint-"},
    13410: {"scan": scan_pedagogy_density, "payload": PAYLOAD_DENSITY,
            "family_fn": density_directory, "floor": 1, "max_files": 2,
            # Carnets sous le plancher : mission de reecriture, un carnet par
            # grain, en tete de file. `first` : prefixes de sous-serie dans
            # l'ordre du dispatch ai-01 c0420 (Probas d'abord, puis ML/RL).
            "floor_payload": PAYLOAD_DENSITY_FLOOR,
            "first": ("Probas", "ML/ApprentissageParRenforcement"),
            # Une PR = les carnets SOUS LE PLANCHER d'un dossier de serie
            # (corps #13410) : un run sur un carnet au-dessus n'est pas livrable.
            "floor_only": True,
            # ROUVERT cote source le 2026-10-07 (frozen_campaigns.py :
            # "#13410 est ROUVERT par decision user (07/10)" ; l'umbrella
            # #11601 reste seul gele). Le drapeau `frozen` porte ici du 25/09
            # au 19/10 datait du gel #17040 et interdisait au feeder de
            # re-mesurer la densite 11 jours apres la reouverture — retire.
            # Le payload porte les regles du redressement #17040 (une lecture
            # consolidee par sortie ; seuil 1200 = repere, pas cible).
            # `cell_inserts` : la mission AJOUTE une cellule markdown par sortie
            # lue. Un carnet epingle par une spec rust_conformance ne peut recevoir
            # que des editions en place (un insert decale les indices epingles).
            # Mesure 03/12 : g42/g44 Metajeux-05 (31 -> 41 cellules) et g30
            # Complexity-03f (24 -> 26) ont chacun consomme un run Vibe pour zero
            # PR possible — le relais refuse (`pinned_spec`). Soustraits par
            # `subtract_underivable`.
            "cell_inserts": True,
            "branch_prefix": "wt/vibe-"},
    # Non gele : premier contrat du ruling user (b) 26/09 — automatiser la
    # source pour que Mistral ne s'arrete plus faute de travail. GO ai-01
    # 26/09 : hors .ipynb (tranche tenue par po-2025:CoursIA #17881),
    # hors docs/, hors .claude/.
    # `concluded_families` (end-of-life, 08/10) : le scanner #17712 voit TOUTES
    # les occurrences, y compris hors perimetre (prose .md, chaines litterales,
    # fixtures) qui ne partiront jamais. Sans ce filtre, chaque epuisement de
    # file re-seme un grain d'une famille deja conclue NOOP — qui SKIP-stale a
    # vie (worktree existant + baseSha qui bouge). Mesure 08/10 : les 3 familles
    # vides (qc, tests, notebook_tools) retirees sur ordre ai-01 sont revenues a
    # la file des le premier rafraichissement. Preuves NOOP : commits de branche
    # qc a7ffc9452 / tests 7a5f72139 / notebook_tools 659fae042 + tip 371224c20
    # (0 retrait, occurrences toutes hors perimetre). Liste SNAPSHOT : une
    # occurrence EN perimetre nouvelle dans une famille conclue exige de la
    # retirer ici (et de nommer --issue 17712 explicitement).
    # notebooks-support (conclue 11/10) : 15 occurrences / 9 fichiers a
    # origin/main, 14 NOOP (prose .md, JSON, CSV, chaines litterales) + 1
    # docstring convertie par CoursIA PR #20281. Sans elle, le grain
    # g1-notebooks-support etait re-seme a chaque rafraichissement (~80 runs
    # NOOP payes le 10/10). Adjudication : CoursIA#17712 c.6102660409 +
    # correction c.6102724597.
    17712: {"scan": scan_tellc_citations, "payload": PAYLOAD_TELLC,
            "family_fn": tellc_family, "floor": 1,
            "concluded_families": {"qc", "tests", "notebook_tools",
                                   "notebooks-support"},
            "branch_prefix": "wt/mistral-tellc-"},
    # 17636 : compteurs quantitatifs en prose. L'UNITE est le FICHIER — le
    # scanner rend UNE entree par fichier (le resume porte le nombre de
    # compteurs et le premier apercu) : `floor` et `max_files` s'entendent
    # donc en FICHIERS, pas en occurrences (compter les occurrences ferait
    # dependre le plancher du nombre de compteurs par fichier : 1 a 42 sur la
    # mesure 03/12). `group` = parts[1] = le domaine (MyIA.AI.Notebooks/<Domaine>).
    # La tranche `.ipynb` est laissee a po-2025:CoursIA (#17881) : le scanner
    # la filtre ; le payload porte deja les regles d'edition markdown des
    # carnets — lever le filtre ne demande aucun changement de payload.
    #
    # Arrive GELE le 03/12 (#5101) : garde de claim BLOCKED sur un marqueur
    # « unowned » + perimetre non arbitre. DEGELE le meme jour, par decision,
    # dans une PR dediee — les deux verrous sont leves : (1) marqueur ferme
    # (ID 7389506998) puis claim `.md` de cette lane pose (ID 7389507556) :
    # `check_issue_claim.py 17636 --repo jsboige/CoursIA` -> CLEAR, exit 0 ;
    # (2) perimetre arbitre par ai-01:CoursIA (ID 7388351744) : tranche `.md`
    # a cette lane, carnets `.ipynb` a po-2025:CoursIA. Seul le drapeau
    # `frozen` change : sizing, payload et axe sont ceux relus dans #5101.
    17636: {"scan": scan_prose_counts, "payload": PAYLOAD_PROSE, "group": 1,
            "floor": 4, "max_files": 8,
            "branch_prefix": "wt/mistral-prose-"},
}


def default_issues():
    """Contrats servis quand l'appelant n'en nomme aucun : les NON geles.

    Historique : #13410 a porte un drapeau `frozen` du 25/09 au 19/10 (gel
    #17040 ; fail-closed car le feeder re-mesure la file SANS filtre
    (vibe-feeder.ps1, Invoke-QueueRefresh) des qu'elle est vide — mesure
    25-26/09 : file reconstruite a 121 grains dont 120 de #13410, dispatches
    g4-g7 en une nuit). La campagne a rouvert cote source le 07/10
    (frozen_campaigns.py) mais le drapeau n'a pas suivi ; retire le 19/10.
    03/12 : #17636 (prose-counts) arrive gele (garde de claim BLOCKED,
    perimetre non arbitre) et est degele le meme jour, PR dediee, une fois
    le marqueur repare, le claim pose (mesure exit 0) et le perimetre
    arbitre — historique des deux verrous sur l'entree CONTRACTS[17636].
    """
    return sorted(i for i, c in CONTRACTS.items() if not c.get("frozen"))


#: Files of the open PRs already read, {head sha: [paths]}. A push changes the key,
#: so an entry never goes stale; only the PRs still open are written back.
PR_PATHS_CACHE = os.path.join(_REPO_ROOT, "outputs", "vibe", "open-pr-paths.json")


def open_prs(slug, repo):
    """Return the files held by any open PR, and all open branches.

    A PR need not name an active contract to occupy a path. Unlike the claim
    guard's self-lane exclusion, the queue also excludes its own PRs: paths
    already delivered must not be seeded again while their PR is open.

    The listing comes from REST (doctrine #4604: the fleet's GraphQL pool runs
    dry for up to an hour), the files from git. GET /pulls/N/files costs one
    call per PR on a quota the fleet shares (it ran dry on 22/12 in the middle of
    such a refresh) and stops at 3000 files without a word (#32023 has 8527).
    Any failure raises: better exit 1 than a queue seeded over open PRs.
    """
    listed, page = [], 1
    while True:
        chunk = json.loads(sh(["gh", "api",
                               "repos/%s/pulls?state=open&per_page=100&page=%d" % (slug, page)]))
        if not isinstance(chunk, list) or not all(_is_listed_pr(p) for p in chunk):
            raise ValueError("Invalid open PR listing on page %s" % page)
        listed.extend(chunk)
        if len(chunk) < 100:
            break
        page += 1
    known = _read_pr_paths()
    paths = {p["head"]["sha"]: known.get(p["head"]["sha"]) for p in listed}
    paths.update(_changed_files(repo, [sha for sha, files in paths.items() if files is None]))
    _write_pr_paths(paths)
    held = {f: p["number"] for p in listed for f in paths[p["head"]["sha"]]}
    return held, {p["head"]["ref"] for p in listed}


def _is_listed_pr(p):
    head = p.get("head") if isinstance(p, dict) else None
    return (isinstance(head, dict) and isinstance(p.get("number"), int)
            and isinstance(head.get("ref"), str) and bool(head["ref"])
            and re.fullmatch(r"[0-9a-f]{40}", str(head.get("sha"))) is not None)


def _changed_files(repo, shas):
    """{sha: paths changed since it left main}. A rename lists both of its paths; a
    stacked PR also lists the files of the PR below it, which are held anyway."""
    # main comes along: compared with an older one, a head that merged main since
    # would list main's own changes. 200 per fetch stays under the Windows line limit.
    for i in range(0, len(shas), 200):
        sh(["git", "-C", repo, "fetch", "-q", "--no-tags", "--no-write-fetch-head",
            "origin", "main"] + shas[i:i + 200])
    out = {}
    for sha in shas:
        diff = sh(["git", "-C", repo, "diff", "--name-only", "--no-renames", "-z",
                   "origin/main...%s" % sha])
        out[sha] = [f for f in diff.split("\0") if f]
    return out


def _read_pr_paths():
    """An absent or damaged cache only costs the reading it would have saved."""
    try:
        with io.open(PR_PATHS_CACHE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if isinstance(v, list) and all(isinstance(f, str) for f in v)}


def _write_pr_paths(paths):
    os.makedirs(os.path.dirname(PR_PATHS_CACHE), exist_ok=True)
    tmp = "%s.%d.tmp" % (PR_PATHS_CACHE, os.getpid())
    with io.open(tmp, "w", encoding="utf-8") as fh:
        json.dump(paths, fh)
    os.replace(tmp, PR_PATHS_CACHE)


CLAIM_TOKEN = re.compile(r"^[\w ./\\-]+\.(?:ipynb|md)$")

#: Age (jours) au-dela duquel un commentaire [CLAIMED ...] paths: sans PR ne
#: retient plus ses chemins.
#:
#: Mesure po-2025 du 04/12 12:19Z (156 commentaires de claim, 398 chemins
#: distincts) : un chemin est tenu si AU MOINS un de ses claims est dans la
#: fenetre — l'age qui decide est donc celui du claim le plus RECENT. Par cet
#: age : <= 1 j : 14 chemins | 1-7 j : 0 | 7-14 j : 10 | > 14 j : 374.
#: La bande 1-7 j est vide, la bande 7-14 j ne l'est PAS : la fenetre de 7 j
#: libere 384 chemins = 374 (> 14 j) + 10 (7-14 j), et non les seuls vieux.
#: C'est voulu : ADR 017 expire un claim d'issue a 24 h, la fenetre de 7 j
#: est deliberement lenient, et un claim de 7 a 14 j sans PR releve de la meme
#: classe que les plus vieux (personne ne tient la PR qui l'a emis).
CLAIM_MAX_AGE_DAYS = 7


def _parse_stamp(value):
    """Datetime aware (UTC assume si la date est naive), ou None si la date est
    absente ou illisible."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)


def claim_expired(created_at, now=None, max_age_days=CLAIM_MAX_AGE_DAYS, updated_at=None):
    """True quand un commentaire [CLAIMED...] n'est plus dans la fenetre.

    Fail-closed : date de creation absente ou illisible, fenetre <= 0 => le
    claim est honore (un claim inconnu n'est jamais traite comme absent).

    `updated_at` : un claim RENEWLE par edition garde son `created_at` et
    perdrait ses chemins au septieme jour malgre le rafraichissement. On
    prend donc le plus frais des deux horodatages — ce qui ne peut que
    RAFRESHIR un claim, jamais l'accelerer. Mesure po-2025 du 04/12 12:19Z :
    0 commentaire de claim reedite dans l'etat courant (l'effet est donc nul
    aujourd'hui) ; la classe est fermee pour l'avenir.
    """
    if not max_age_days or max_age_days <= 0:
        return False
    stamp = _parse_stamp(created_at)
    if stamp is None:
        return False
    updated = _parse_stamp(updated_at)
    if updated is not None and updated > stamp:
        stamp = updated
    now = time.time() if now is None else now
    return now - stamp.timestamp() > max_age_days * 86400


def claimed_paths(bodies):
    """Paths cites par des commentaires [CLAIMED...] sans PR encore ouverte.

    Le 17/09 sur #16472, la fournée 1 a ete claimée par commentaires
    [CLAIMED-AMEND] (4 posts, ~25 fichiers, aucune PR) : invisible pour une
    deconfliction basee sur les PRs seules — exactement la classe de boucle
    de re-dispatch fermee sur #15719.
    """
    out = set()
    for body in bodies or []:
        if "[CLAIMED" not in body or "paths:" not in body:
            continue
        tail = body.split("paths:", 1)[1]
        for tok in re.split(r"[,\n]", tail):
            tok = tok.strip().rstrip(".").strip()
            if CLAIM_TOKEN.match(tok):
                out.add(tok.replace("\\", "/"))
    return out


def issue_claims(slug, issues, now=None, max_age_days=CLAIM_MAX_AGE_DAYS, expired=None):
    """Commentaires [CLAIMED...] par issue — REST pagine (lot 7b, #4150).

    Remplace `gh issue view N --json comments` (GraphQL) : l'endpoint de
    commentaires pagine a 30 par defaut et l'ancienne forme plafonnait les
    longues files — per_page=100 + boucle rendent tout, structurellement.
    Une reponse illisible ou incomplete interdit la deconfliction : un claim
    inconnu ne doit jamais etre traite comme absent.

    Fenetre d'age (04/12) : un claim plus vieux que max_age_days ne retient
    plus ses chemins — il ne reste qu'un claim sans PR, et l'ensemble ne
    connaissait aucune peremption. Un chemin tenu aussi par un claim dans la
    fenetre reste retenu. Quand un ensemble est passe en `expired`, il recoit
    les chemins liberes. Une fenetre <= 0 honore tous les claims (avant).

    `updated_at` est lu pour un claim RENOUVE par edition : le chemin survit
    alors que `created_at` reste vieux.
    """
    paths, released = set(), set()
    for issue in issues:
        page = 1
        while True:
            out = sh(["gh", "api",
                      "repos/%s/issues/%s/comments?per_page=100&page=%d" % (slug, issue, page)])
            try:
                comments = json.loads(out)
            except ValueError as exc:
                raise ValueError("Cannot read claims for issue %s page %s" % (issue, page)) from exc
            if not isinstance(comments, list) or any(
                    not isinstance(c, dict) or not isinstance(c.get("body"), str)
                    for c in comments):
                raise ValueError("Invalid claims for issue %s page %s" % (issue, page))
            for c in comments:
                found = claimed_paths([c.get("body") or ""])
                if not found:
                    continue
                if claim_expired(c.get("created_at"), now, max_age_days,
                                 updated_at=c.get("updated_at")):
                    released |= found
                else:
                    paths |= found
            if len(comments) < 100:
                break
            page += 1
    if expired is not None:
        expired |= released - paths
    return paths


def merged_branches(slug, branches):
    """Which of these grain branches carry a MERGED PR -- exact per-branch lookup.

    open_prs() only ever sees `--state open`, so a grain whose work HAS been
    merged falls out of `open_branches` and looks in-flight again: keepable()
    keeps it as long as its worktree carries commits, the feeder SKIPs it on
    the stale baseSha every tick, and the refresh re-keeps it forever. Once
    the worktree is gone the feeder re-seeds the base and REPLAYS it -- a paid
    run on work already merged.

    Measured 2026-09-14 on g1-genai: delivered by #16041 (00:19:53Z) and
    #16067 (03:57:44Z), it SKIP-looped from the first tick after the merge,
    and was replayed at 07:16:01Z as soon as its worktree was removed.

    The lookup is per QUEUED branch with `--head`, not a bulk
    `--state merged --limit N` row window: at the measured CoursIA rate 300
    rows span ~58 h, and a merged grain still queued past the window would
    become invisible -- reopening the exact replay this closes (#3755
    review; reliquat of #3643). One call per queued branch (the queue holds a handful), with no
    dependence on how fast history scrolls.

    An unreadable lookup aborts refresh: an unknown delivery state must not
    be mistaken for an undelivered branch and used to regenerate work.

    `head` must be `owner:branch`. Without the owner GitHub ignores the filter
    and answers with every closed PR, so any merged one marked every queued
    branch delivered (measured 2026-12-25: 291 of 291). Grain branches live in
    the repo itself; a row for another branch means the filter was not applied.
    """
    owner = slug.split("/", 1)[0]
    delivered = set()
    for b in sorted(branches):
        # Lot 7b (#4150) : REST par branche — `state=merged` n'existe pas en
        # REST : state=closed puis filtre merged_at (meme sémantique que
        # l'ancien --state merged ; une PR fermée non mergée ne compte pas).
        # state=closed + filtre merged_at, pagination complète de CETTE branche.
        # Le filtre sans owner retrouve aussi les têtes de fork (review #4645) ;
        # `any` évite qu'une fermeture non-mergée récente masque un merge ancien.
        # Une page pleine de 100 PR fermées ne prouve pas l'absence de merge :
        # continuer jusqu'à la page courte ou au merge, sans fenêtre implicite.
        page = 1
        while True:
            out = sh(["gh", "api",
                      "repos/%s/pulls?state=closed&head=%s:%s&per_page=100&page=%d" % (slug, owner, b, page)])
            try:
                prs = json.loads(out)
            except ValueError as exc:
                raise ValueError("Cannot read merged PRs for branch %s page %s" % (b, page)) from exc
            if not isinstance(prs, list) or any(
                    not isinstance(p, dict) or "merged_at" not in p or
                    (p["merged_at"] is not None and not isinstance(p["merged_at"], str))
                    for p in prs):
                raise ValueError("Invalid merged PRs for branch %s page %s" % (b, page))
            if any((p.get("head") or {}).get("ref") != b for p in prs):
                raise ValueError("head filter not applied for branch %s page %s" % (b, page))
            if any(p["merged_at"] for p in prs):
                delivered.add(b)
                break
            if len(prs) < 100:
                break
            page += 1
    return delivered


def split_domain(files, max_files=None):
    """Cut one domain's files into BALANCED chunks of <= max_files.

    A greedy cut of max_files-then-tail leaves an under-floor tail on every
    domain that overflows, and a tail has no same-domain home — it then leaks
    into an unrelated grain, which is how QuantConnect files once ended up in a
    GameTheory fournee. Spreading the heaviest files round-robin across
    ceil(n/max_files) chunks keeps every chunk above the floor instead.
    """
    max_files = MAX_FILES if max_files is None else max_files
    items = sorted(files.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    n_chunks = max(1, -(-len(items) // max_files))
    chunks = [{} for _ in range(n_chunks)]
    for i, (path, fs) in enumerate(items):
        chunks[i % n_chunks][path] = fs
    return chunks


def plan(free, group_idx=1, pour_idx=1, floor=None, max_files=None, group_fn=None,
         famine=False):
    """Bins that honour the fournee contract, plus the unusable leftover.

    `floor`/`max_files` viennent du contrat (CONTRACTS) : le moule findings
    (FLOOR=10) n'exprime pas #13410, dont l'unite est le notebook sous le
    seuil — grain = 1-2 notebooks. `group_fn` (contrat #17712) remplace
    l'axe par-segment par une famille metier ET borne le versement a la
    famille : une PR par famille ne se verse jamais chez sa voisine.

    `famine=True` (levier de lane, PAS le regime automatique) accepte le
    residu sous plancher qui tient dans `max_files` comme grain FAMINE_BIN —
    quand l'alternative est zero dispatch, le plancher cede : il est une
    economie de review, pas une loi (mandat vibe-burn, 16/10).
    """
    floor = FLOOR if floor is None else floor
    max_files = MAX_FILES if max_files is None else max_files
    def grain_key(p):
        if group_fn is not None:
            return group_fn(p)
        parts = p.split("/")
        # parts[group_idx] n'est une famille que s'il existe un segment PLUS
        # PROFOND (le fichier) : un notebook pose directement sous le domaine
        # (GameTheory/GameTheory-04b.ipynb) aurait sinon le NOM DE FICHIER
        # pour famille — une famille singleton sous le plancher, mesuré 17/09.
        if len(parts) > group_idx + 1:
            return parts[group_idx]
        return parts[1] if len(parts) > 1 else "divers"

    def pour_key(p):
        # Avec family_fn (#17712), le versement suit la famille : une poche
        # sous plancher ne se verse JAMAIS hors de sa famille, sinon la PR
        # melangerait deux familles — ce que le contrat interdit.
        if group_fn is not None:
            return group_fn(p)
        parts = p.split("/")
        return parts[pour_idx] if len(parts) > pour_idx else "divers"

    by_domain = collections.defaultdict(dict)
    pour_of = {}
    for p, f in free.items():
        by_domain[grain_key(p)][p] = f
        pour_of[p] = pour_key(p)

    bins, pockets = [], []
    for dom in sorted(by_domain, key=lambda d: -n_findings(by_domain[d])):
        chunks = split_domain(by_domain[dom], max_files)
        for i, ch in enumerate(chunks):
            name = dom if len(chunks) == 1 else "%s-%d" % (dom, i + 1)
            entry = [name, ch, dom, pour_key(next(iter(ch)))]
            (bins if n_findings(ch) >= floor else pockets).append(entry)

    # Une poche se verse d'abord chez un grain CONFORME de sa FAMILLE, puis —
    # meme mecanisme qu'#15719 au niveau domaine — chez un grain conforme de
    # son DOMAINE qui a de la place : agrandir une fournee de son propre
    # domaine reste une fournee. Passer la frontiere du domaine n'est tolere
    # que comme residu explicite.
    residual = {}
    for name, ch, family, pour in pockets:
        host = None
        for b in bins:
            if (b[2] == family or b[3] == pour) \
                    and len(b[1]) + len(ch) <= max_files \
                    and (host is None or n_findings(b[1]) < n_findings(host[1])):
                host = b
        if host is not None:
            host[1].update(ch)
        else:
            residual.update(ch)
    if residual:
        if n_findings(residual) >= floor and len(residual) <= max_files:
            bins.append(["residu-petits-domaines", residual, "residu", "residu"])
        elif famine and len(residual) <= max_files:
            print("FAMINE: residu sous plancher accepte en voie legere (%d findings / %d fichiers): %s"
                  % (n_findings(residual), len(residual),
                     ", ".join(sorted(residual)[:8])))
            bins.append([FAMINE_BIN, residual, "residu", "residu"])
        else:
            print("WARN: residu non livrable laisse hors file (%d findings / %d fichiers): %s"
                  % (n_findings(residual), len(residual),
                     ", ".join(sorted(residual)[:8])))
    return [(b[0], b[1]) for b in bins]


def keepable(queue, base, delivered_branches, held=None):
    """In-flight grains survive; delivered ones leave the queue.

    `delivered_branches` carries BOTH states on purpose: a branch with an open
    PR has its work staged, one with a merged PR has it landed. In both cases
    there is nothing left for the grain to do -- and a grain kept past its
    merge is not merely idle, it is replayable (see merged_branches).

    A delivered NAME is not proof that this GRAIN is delivered, though: grain
    IDs and branch names are positional, and `wt/vibe-g1-genai` was already
    reused by several merged PRs with diverged tips, which is what happens
    when a deterministic grain ID comes back after a queue drain (#3755
    review; reliquat of #3643). A delivered branch is therefore dropped only when its worktree is
    ABSENT or provably EMPTY (no commits beyond base — or beyond `origin/main`
    when the recorded base is no longer reachable; nothing dirty); a
    delivered name carrying an ahead/dirty worktree is an in-flight
    generation that merely reuses the name, and the grain stays.

    `held` (path -> PR number, from open_prs) adds a third state, measured
    03/12: an in-flight grain whose EVERY target is held by an open PR can
    never be relayed, because the relay delivers from its own worktree and
    those files are refused there (`open_pr_files`). Staying in the queue, it
    is re-dispatched tick after tick for zero possible PR: 7 of the 20 queued
    grains were in exactly that state (24 held targets, 9 pinned, 4 twin), and
    at PT1H15M that is ~3,3 EUR of Vibe spent on nothing. Dropped here; nothing
    is deleted -- the worktree stays on disk, and its files only re-enter
    `free` once the holding PR leaves.
    """
    held = held or {}
    keep, dropped = [], []
    for g in queue.get("grains") or []:
        wt = g.get("worktree") or ""
        branch = g.get("branch") or ""
        in_flight = False
        if os.path.isdir(wt):
            # The recorded base can vanish from the shared repo when origin/main
            # is rewritten: four in-flight grains carried a base no longer
            # reachable (measured 03/12), and one unresolvable revision aborted
            # the whole reseed with "Invalid revision range". The question here
            # is only "does this tree carry work beyond the mainline", so fall
            # back to origin/main, and when even that is unreadable keep the
            # grain: an instrument that cannot see must not drop work.
            ahead = ""
            for ref in (base, "origin/main"):
                if not ref:
                    continue
                out = sh(["git", "-C", wt, "rev-list", "--count", "%s..HEAD" % ref],
                         check=False).strip()
                if out.isdigit():
                    ahead = out
                    break
            if not ahead:
                print("WARN: etat du worktree illisible (%s) — grain %s conserve" % (wt, g.get("id")))
                keep.append(g)
                continue
            dirty = sh(["git", "-C", wt, "status", "--porcelain"]).strip()
            in_flight = int(ahead) > 0 or bool(dirty)
        targets = payload_paths(g)
        if targets and targets <= set(held):
            print("WARN: grain %s — ses %d cibles sont toutes tenues par une PR ouverte, retire (aucune PR possible, relais inclus): %s"
                  % (g.get("id"), len(targets),
                     ", ".join("#%s %s" % (held[t], t.rsplit("/", 1)[-1])
                               for t in sorted(targets))[:200]))
            dropped.append(g.get("id"))
            continue
        if branch in delivered_branches:
            if in_flight:
                print("WARN: branche livree %s reutilisee par un worktree en vol — grain %s conserve (generation en cours)"
                      % (branch, g.get("id")))
                keep.append(g)
            else:
                dropped.append(g.get("id"))
            continue
        if in_flight:
            keep.append(g)
    return keep, dropped


def payload_paths(g):
    """Only the targetPath block — the recipe bullets also start with '- '."""
    inside, out = False, set()
    for line in (g.get("payload") or "").splitlines():
        s = line.strip()
        if s.startswith("targetPath"):
            inside = True
            continue
        if inside and (s.startswith("worktree:") or s.startswith("branch:")):
            break
        if inside and (s == "-" or s.startswith("- ")):
            out.add(s[1:].strip())
    return out


DISPATCH_WINDOW_HOURS = 24
PAYLOAD_PREFIX = "vibe-feeder-payload-"


def dispatched_paths(queue, payload_dir=None, now=None, hours=DISPATCH_WINDOW_HOURS):
    """Targets of grains the feeder dispatched recently and that left the queue.

    The feeder pops a grain from the queue when it dispatches it and writes its
    payload to %TEMP%/vibe-feeder-payload-<id>.json. From then until the relay
    opens a PR, the grain's files are in no conflict set: not in the queue (so
    keepable() never sees them), not in an open PR, not claimed. A refresh in
    that window re-planned them, and Vibe worked the same notebook twice
    (30/11: g39/g41/g42 live while the queue was rebuilt). The payload file is
    the one trace of the dispatch on this seat; its mtime is the dispatch time.

    Grains still in the queue are skipped: they are re-planned normally, and a
    grain re-queued after a failed run must not reserve its own files.
    Returns (paths, ids).
    """
    payload_dir = payload_dir or tempfile.gettempdir()
    now = time.time() if now is None else now
    queued = {g.get("id") for g in queue.get("grains") or []}
    paths, ids = set(), []
    try:
        names = os.listdir(payload_dir)
    except OSError:
        return paths, ids
    for name in sorted(names):
        if not (name.startswith(PAYLOAD_PREFIX) and name.endswith(".json")):
            continue
        gid = name[len(PAYLOAD_PREFIX):-len(".json")]
        if gid in queued:
            continue
        full = os.path.join(payload_dir, name)
        try:
            if now - os.path.getmtime(full) > hours * 3600:
                continue
            with io.open(full, encoding="utf-8-sig") as fh:
                content = json.load(fh).get("content") or ""
        except (OSError, ValueError, AttributeError):
            continue
        found = payload_paths({"payload": content})
        if found:
            paths |= found
            ids.append(gid)
    return paths, ids


def recovery_reservations(queue):
    """Build a conservative manifest; never infer that a backup grain is free."""
    grains = queue.get("grains")
    if not isinstance(grains, list):
        raise ValueError("Invalid recovery queue")
    paths = set()
    ids, branches, worktrees = set(), set(), set()
    for grain in grains:
        if not isinstance(grain, dict) or any(
                not isinstance(grain.get(key), str) or not grain[key].strip()
                for key in ("id", "branch", "worktree", "payload")):
            raise ValueError("Recovery grain lacks reservation identity")
        wt = ntpath.normcase(ntpath.normpath(grain["worktree"]))
        if grain["id"] in ids or grain["branch"] in branches or wt in worktrees:
            raise ValueError("Duplicate recovery reservation identity")
        ids.add(grain["id"])
        branches.add(grain["branch"])
        worktrees.add(wt)
        lines = grain["payload"].splitlines()
        payload_worktrees = [line.strip().split(":", 1)[1].strip() for line in lines
                             if line.strip().startswith("worktree:")]
        payload_branches = [line.strip().split(":", 1)[1].strip() for line in lines
                            if line.strip().startswith("branch:")]
        if (len(payload_worktrees) != 1 or len(payload_branches) != 1
                or ntpath.normcase(ntpath.normpath(payload_worktrees[0])) != wt
                or payload_branches[0] != grain["branch"]):
            raise ValueError("Recovery payload identity does not match grain")
        headers = [i for i, line in enumerate(lines) if line.strip() == "targetPath:"]
        if len(headers) != 1:
            raise ValueError("Recovery grain has ambiguous target block")
        targets = []
        for line in lines[headers[0] + 1:]:
            item = line.strip()
            if item.startswith("worktree:"):
                break
            if not item.startswith("- ") or not item[2:].strip():
                raise ValueError("Recovery grain has invalid target block")
            target = item[2:].strip()
            normalized = ntpath.normpath(target)
            if (ntpath.splitdrive(target)[0] or target.startswith(('/', '\\'))
                    or normalized in ('.', '..') or normalized.startswith('..\\')):
                raise ValueError("Recovery grain has invalid target path")
            targets.append(target)
        else:
            raise ValueError("Recovery grain has unterminated target block")
        if not targets:
            raise ValueError("Recovery grain lacks target paths")
        paths.update(targets)
    return {"version": 1, "grains": grains, "paths": sorted(paths)}


def create_recovery_manifest(path, queue):
    """Publish a complete manifest once, without replacing an existing one."""
    manifest = recovery_reservations(queue)
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp",
                                     dir=os.path.dirname(os.path.abspath(path)))
    try:
        with io.open(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        # A hard link publishes the completed file without overwriting a rival.
        os.link(temporary, path)
    finally:
        os.unlink(temporary)


def read_recovery_manifest(path):
    """Reject incomplete or inconsistent manifests rather than freeing work."""
    with open(path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("Invalid recovery manifest version")
    expected = recovery_reservations(manifest)
    if manifest.get("paths") != expected["paths"]:
        raise ValueError("Inconsistent recovery manifest paths")
    return manifest


def recovery_conflicts(grain, manifest):
    """Fail closed on malformed candidates and compare Windows path aliases."""
    candidate = recovery_reservations({"grains": [grain]})
    norm = lambda path: ntpath.normcase(ntpath.normpath(path))
    targets = {norm(p) for p in candidate["paths"]}
    for reserved in manifest["grains"]:
        if (grain["id"] == reserved["id"] or grain["branch"] == reserved["branch"]
                or norm(grain["worktree"]) == norm(reserved["worktree"])):
            return True
    return bool(targets & {norm(p) for p in manifest["paths"]})


def exclude_recovery_targets(free, manifest):
    """Exclude every quarantined target, including Windows path aliases."""
    reserved = {ntpath.normcase(ntpath.normpath(p)) for p in manifest["paths"]}
    return {p: value for p, value in free.items()
            if ntpath.normcase(ntpath.normpath(p)) not in reserved}


def available_grain_name(index, slug, prefix, wt_root, reserved_ids, reserved_branches,
                         reserved_worktrees=()):
    """Do not assign a new grain an existing reservation or worktree."""
    normalized_worktrees = {ntpath.normcase(ntpath.normpath(p)) for p in reserved_worktrees}
    suffix = 1
    while True:
        gid = "g%d-%s%s" % (index, slug, "" if suffix == 1 else "-%d" % suffix)
        branch = prefix + gid
        wt = "%s/%s" % (wt_root.rstrip("/"), gid)
        if (gid not in reserved_ids and branch not in reserved_branches
                and ntpath.normcase(ntpath.normpath(wt)) not in normalized_worktrees
                and not os.path.lexists(wt)):
            return gid, branch, wt
        suffix += 1


def subtract_concluded_families(free, contract):
    """`concluded_families` (end-of-life, 08/10) : retire de `free` les
    fichiers des familles closes, APRES deconfliction. Les contrats sans la
    cle (ou sans family_fn) sortent INTACTS — meme objet, aucun filtrage."""
    concluded = contract.get("concluded_families")
    if not (concluded and contract.get("family_fn")):
        return free
    family_fn = contract["family_fn"]
    return {p: f for p, f in free.items() if family_fn(p) not in concluded}


RUST_CONFORMANCE_DIR = os.path.join("scripts", "notebook_tools", "rust_conformance.d")
# Cle de TETE `python|csharp|rust: <chemin>` (jumeau du triplet). Les cles IMBRIQUEES
# `sides.<lang>:` portent une cellule sur la ligne suivante : espaces horizontales
# seulement, jamais \s (qui franchirait la fin de ligne).
PINNED_LINE = re.compile(r"^[ \t]*(?:python|csharp|rust):[ \t]*"
                         r"(MyIA\.AI\.Notebooks/\S+\.ipynb)[ \t]*\r?$", re.M)


def pinned_notebooks(scan_wt):
    """Carnets epingles indice par cellule par une spec `rust_conformance.d`.

    Meme lecteur que le relais (`.tmp/relay_vibe_grain.py`, `pinned_spec`) : chaque
    YAML de `scripts/notebook_tools/rust_conformance.d` nomme ses jumeaux Python,
    C# et Rust. Fail-closed : un registre absent ou illisible leve — autrement le
    filtre se retirerait en silence et les carnets epingles repartiraient en grain.
    """
    root = os.path.join(scan_wt, RUST_CONFORMANCE_DIR)
    if not os.path.isdir(root):
        raise ValueError("rust_conformance registry unreadable under %s" % scan_wt)
    pinned = set()
    for name in sorted(os.listdir(root)):
        if not name.endswith(".yaml"):
            continue
        with open(os.path.join(root, name), encoding="utf-8") as fh:
            pinned.update(PINNED_LINE.findall(fh.read()))
    if not pinned:
        raise ValueError("rust_conformance registry empty under %s" % scan_wt)
    return pinned


def subtract_underivable(free, contract, pinned):
    """Retire de `free` les cibles qu'AUCUN grain du contrat ne peut livrer.

    - `*_en.ipynb` : traductions DERIVEES (garde CoursIA #10332). Une edition
      protonique est refusee par la CI puis ecrasee a la derivation suivante
      (#29414 fermee pour cette raison) — pour TOUS les contrats.
    - carnet de `pinned`, seulement pour un contrat `cell_inserts` : la spec
      rust_conformance epingle des indices de cellule, un insert les decale et
      rougit main apres fusion. Les contrats d'edition en place (tables,
      hierarchie, citations) ne changent pas le nombre de cellules. Un carnet
      sous le plancher (FLOOR_MARK) reste : sa mission reecrit sans inserer.
    """
    inserts = contract.get("cell_inserts")
    return {p: f for p, f in free.items()
            if not p.endswith("_en.ipynb")
            and not (inserts and p in pinned
                     and not str(f[0]).startswith(FLOOR_MARK))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="D:/dev/CoursIA", help="clone CoursIA (jamais le cwd de session)")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--slug", default="jsboige/CoursIA")
    ap.add_argument("--issue", type=int, action="append", default=None,
                    help="contrat(s) a ravitailler (defaut: les contrats NON geles ; "
                         "un contrat gele ne s'obtient qu'en le nommant explicitement)")
    ap.add_argument("--queue", default=DEFAULT_QUEUE,
                    help="file de sortie (defaut: <repo du script>/outputs/vibe/feeder-queue.json, "
                         "ancrage feeder — jamais le cwd de session)")
    ap.add_argument("--scan-wt", default="D:/dev/CoursIA-vibe/_scan-queue")
    ap.add_argument("--wt-root", default="D:/dev/CoursIA-vibe")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--recovery-manifest", help="experimental quarantine manifest (dry-run only)")
    ap.add_argument("--simulate-backup", action="store_true",
                    help="simulate from backup, reserving every grain (dry-run only)")
    ap.add_argument("--inspect-backup", action="store_true",
                    help="read and validate backup only; no scan, network or writes")
    ap.add_argument("--famine", action="store_true",
                    help="accepte le residu sous plancher comme grain voie legere "
                         "(levier de lane sur la metrique du mandat vibe-burn ; "
                         "le feeder appelle SANS ce flag)")
    ap.add_argument("--claim-max-age-days", type=float, default=CLAIM_MAX_AGE_DAYS,
                    help="un commentaire [CLAIMED ...] paths: sans PR plus vieux que N jours "
                         "ne retient plus ses chemins ; 0 = honorer tous les claims (avant)")
    ap.add_argument("--print-conflicts", action="store_true",
                    help="imprime le conflict set (JSON: held/claims/released/"
                         "released_and_free/branches) et "
                         "sort AVANT le scan, sans ecrire la file -- pour un semis "
                         "voie legere hors CONTRATS : le semis 16/10 listait les "
                         "PRs tenues a la main et a duplique #21032 ; tout semis "
                         "soustrait cet export, jamais une liste manuelle")
    args = ap.parse_args()

    if args.inspect_backup:
        if args.simulate_backup or args.recovery_manifest or args.print_conflicts:
            raise ValueError("Backup inspection cannot be combined with other recovery modes")
        manifest = recovery_reservations(load_queue(os.path.abspath(args.queue) + ".bak"))
        print(json.dumps({"grains": len(manifest["grains"]), "paths": len(manifest["paths"])}))
        return

    issues = args.issue or default_issues()

    if args.print_conflicts:
        # Union d'office : contrats actifs + numeros explicites. Le semis voie
        # legere ne doit pas reconstituer la liste des PRs a soustraire (piege
        # du 16/10 : seules les PRs "connues" etaient exclues, #21032 a fuit).
        # On sort avant le scan : un numero hors CONTRACTS (#19241) doit passer
        # sans KeyError, sans scan-wt, sans ecriture de file.
        issues = sorted(set(issues) | set(default_issues()))
        held, open_branches = open_prs(args.slug, args.repo)
        released = set()
        claims = issue_claims(args.slug, issues, max_age_days=args.claim_max_age_days,
                              expired=released)
        # R2 : le chemin de diagnostic applique la fenetre — il doit donc dire
        # ce qu'elle jette. `released` = chemins dont le claim n'est plus
        # honore ; `released_and_free` = ceux qu'aucune PR ouverte ne tient
        # encore (R3 : ne pas promettre "planifiable" ce qui reste tenu).
        print(json.dumps({
            "held": held,
            "claims": sorted(claims),
            "released": sorted(released),
            "released_and_free": sorted(released - set(held)),
            "branches": sorted(b for b in open_branches if b),
        }, ensure_ascii=False))
        return

    if (args.recovery_manifest or args.simulate_backup) and not args.dry_run:
        raise ValueError("Recovery integration is experimental: dry-run only")
    if args.recovery_manifest and args.simulate_backup:
        raise ValueError("Choose one recovery source")
    queue_path = os.path.join(os.getcwd(), args.queue)
    # Remembered for publication (#4946): a queue loaded at start and gone
    # after the scan is a lost queue, even with no .bak beside it.
    queue_existed = os.path.exists(queue_path)
    seen = None  # text parsed at load; simulate-backup is dry-run, never publishes
    if args.simulate_backup:
        old = load_queue(queue_path + ".bak")
        manifest = recovery_reservations(old)
    else:
        manifest = (read_recovery_manifest(args.recovery_manifest) if args.recovery_manifest
                    else {"version": 1, "grains": [], "paths": []})
        old, seen = load_queue_snapshot(queue_path)
    base = fresh_base(args.repo, args.base)
    print("base: %s | contrats: %s" % (base, ", ".join("#%d" % i for i in issues)))

    scan_wt = ensure_scan_wt(args.repo, base, args.scan_wt)
    held, open_branches = open_prs(args.slug, args.repo)
    released = set()
    claims = issue_claims(args.slug, issues, max_age_days=args.claim_max_age_days,
                          expired=released)
    print("deconfliction: %d tenus par une PR ouverte | %d claims sans PR (%s)"
          % (len(held), len(claims), ", ".join("#%d" % i for i in issues)))
    if released:
        # R3 : un claim expire ne libere pas un chemin qu'une PR ouverte tient
        # encore — dire les deux nombres, ne promettre que le second.
        free = released - set(held)
        print("claims sans PR de plus de %g j, non honorés : %d chemin(s)"
              % (args.claim_max_age_days, len(released)))
        print("dont aucune PR ouverte ne les tient (de nouveau planifiables) : %d chemin(s)"
              % len(free))

    queue_branches = {g.get("branch") for g in (old.get("grains") or []) if g.get("branch")}
    delivered = open_branches | merged_branches(args.slug, queue_branches)
    print("branches livrees (ouvertes + merged au lookup exact par branche): %d" % len(delivered))
    keep, dropped = keepable(old, base, delivered, held)
    keep = [g for g in keep if not recovery_conflicts(g, manifest)] if manifest["grains"] else keep
    if dropped:
        print("retires de la file (livres, ou cibles toutes tenues par une PR ouverte): %s"
              % ", ".join(dropped))
    kept_paths = set()
    for g in keep:
        kept_paths |= payload_paths(g)
    sent_paths, sent_ids = dispatched_paths(old)
    if sent_ids:
        print("dispatches < %dh hors file: %d fichier(s) reserves (%s)"
              % (DISPATCH_WINDOW_HOURS, len(sent_paths), ", ".join(sent_ids)))
    kept_paths |= sent_paths

    grains = list(keep)
    reserved_ids = {g.get("id") for g in old.get("grains", []) if g.get("id")}
    reserved_ids.update(g["id"] for g in manifest["grains"])
    reserved_branches = {g["branch"] for g in manifest["grains"]}
    reserved_worktrees = {g["worktree"] for g in manifest["grains"]}
    total, n_planned = 0, 0
    pinned = set()
    if any(CONTRACTS[i].get("cell_inserts") for i in issues):
        pinned = pinned_notebooks(scan_wt)
        print("carnets epingles rust_conformance (hors contrat densite) : %d" % len(pinned))
    for issue in issues:
        contract = CONTRACTS[issue]
        found = contract["scan"](scan_wt)
        free = {p: f for p, f in found.items()
                if p not in held and p not in kept_paths and p not in claims}
        free = exclude_recovery_targets(free, manifest)
        # Cibles non livrables (traductions _en derivees, carnets epingles pour
        # un contrat qui insere des cellules) : soustraites AVANT le plan. Un
        # grain forme dessus consomme un run Vibe sans PR possible (03/12).
        n_before = len(free)
        free = subtract_underivable(free, contract, pinned)
        if n_before != len(free):
            print("#%d: cibles non livrables soustraites: %d fichier(s) — "
                  "traductions _en derivees / carnets epingles rust_conformance"
                  % (issue, n_before - len(free)))
        # Familles CONCLUES (end-of-life, 08/10) : soustraites APRES la
        # deconfliction, pour que le compte imprime distingue « plus rien de
        # libre » de « libre mais famille close ». Le filtre ne touche que les
        # contrats qui portent `concluded_families`.
        concluded = contract.get("concluded_families")
        if concluded and contract.get("family_fn"):
            n_before = len(free)
            free = subtract_concluded_families(free, contract)
            print("#%d: familles conclues soustraites: %d fichier(s) — %s"
                  % (issue, n_before - len(free), ", ".join(sorted(concluded))))
        print("#%d: scan %d fichiers avec findings | %d libres apres deconfliction"
              % (issue, len(found), len(free)))
        if not free:
            continue
        low = {p: f for p, f in free.items()
               if contract.get("floor_payload") and str(f[0]).startswith(FLOOR_MARK)}
        rest = {p: f for p, f in free.items() if p not in low}
        if contract.get("floor_only") and rest:
            print("#%d: %d carnet(s) au-dessus du plancher hors contrat de livraison"
                  % (issue, len(rest)))
            rest = {}
        batches = [(low, contract.get("floor_payload"), 1),
                   (rest, contract.get("payload"), contract.get("max_files"))]
        first = contract.get("first", ())
        rank = lambda name: next((i for i, p in enumerate(first) if name.startswith(p)), len(first))
        for subset, payload, max_files in batches:
            if not subset:
                continue
            planned = plan(subset, contract.get("group", 1),
                           floor=contract.get("floor"),
                           max_files=max_files,
                           group_fn=contract.get("family_fn"),
                           famine=args.famine)
            for name, ch in sorted(planned, key=lambda x: (rank(x[0]), x[0])):
                n_planned += 1
                i = len(grains) + 1
                slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:38]
                prefix = contract.get("branch_prefix", "wt/mistral-")
                # Un nom deja porte par une PR ouverte ou livree rend le grain
                # INDISPATCHABLE : Prepare-Worktree rattache la branche existante
                # seulement si elle n'a RIEN d'avance, sinon le tick le SKIP a chaque
                # passage (mesure 25/09 : `g2-residu-petits-domaines` portait la
                # branche d'une PR du 15/09, deja mergee -> grain neuf jamais parti).
                # Le generateur connait deja les noms pris : il decale la generation
                # au lieu d'emettre un nom brule.
                gid, branch, wt = available_grain_name(
                    i, slug, prefix, args.wt_root, reserved_ids,
                    delivered | queue_branches | reserved_branches, reserved_worktrees)
                reserved_ids.add(gid)
                delivered.add(branch)
                targets = "\n".join("- %s" % p for p, _ in sorted(ch.items()))
                # Discriminant de generation (#3755) : wtHead part VIDE. Un grain
                # neuf n'a jamais de worktree ici -- available_grain_name refuse
                # tout chemin existant (os.path.lexists) -- donc aucune tete a
                # capturer. Le feeder le renseigne quand il recale le grain sur
                # une nouvelle base (Update-StaleGrainBase et balayage stale :
                # wtHead = origin/main) ; tant qu'il est vide, le garde d'eviction
                # de vibe-feeder.ps1 (`-and $g.wtHead`) ne s'arme pas.
                # Ceci ne vaut que pour les grains NOUVEAUX : un grain reporte
                # (keepable) garde son objet tel quel, wtHead rempli compris.
                # FAMINE_BIN est un grain plan par plan(), pas un nom libre : le
                # marqueur "famine" porte la provenance jusqu'au relais (note dans
                # le payload, drapeau lisible dans la file).
                is_famine = (name == FAMINE_BIN)
                grains.append({
                    "id": gid, "issue": issue, "baseSha": base, "wtHead": "",
                    "worktree": wt, "branch": branch,
                    "payload": payload.format(
                        gid=gid, base=base, targets=targets, worktree=wt, branch=branch,
                        cells=(floor_lines(ch, pinned) if subset is low
                               else uncovered_lines(ch) if "{cells}" in payload else ""))
                    + (FAMINE_PAYLOAD_NOTE if is_famine else ""),
                    **({"plancher": True} if subset is low else {}),
                    **({"famine": True} if is_famine else {}),
                })
                n, k = n_findings(ch), len(ch)
                ok = (n >= contract.get("floor", FLOOR)
                      and k <= (max_files or MAX_FILES))
                print("  %-42s findings=%-3d fichiers=%-3d %s"
                      % (gid, n, k, "FAMINE" if is_famine else
                         ("OK" if ok else "HORS CONTRAT")))
            total += sum(n_findings(ch) for _, ch in planned)
    if n_planned == 0:
        print("aucun finding libre — file inchangee")
        return
    grains.sort(key=lambda g: not g.get("plancher"))  # tri stable

    out = {
        "_comment": ("File de travail des grains Mistral Vibe (po-2025). Reconstruite par "
                     "scripts/scheduling/refresh-vibe-queue.py sur re-scan frais de %s : %d unites "
                     "libres mesurees (findings ; pour #13410, carnets sous le plancher ou a sorties sans lecture), %d tenues par "
                     "des PR ouvertes et %d claims sans PR (%s), planifiees en %d grain(s) dont la "
                     "taille est propre a chaque contrat. Les grains en vol non livres sont "
                     "conserves tels quels."
                     % (base[:12], total, len(held), len(claims),
                        ", ".join("#%d" % i for i in issues), n_planned)),
        "grains": grains,
    }

    if args.dry_run:
        print("\n[DRY-RUN] %d grain(s) au total, %d findings planifies — file non ecrite"
              % (len(grains), total))
        return
    rotated = False
    if os.path.exists(queue_path):
        with io.open(queue_path, encoding="utf-8", newline="") as fh:
            previous = fh.read()
        if previous != seen:
            # Another writer published since the load (#4946), or created the
            # queue on a fresh seat. Nothing is written: not the .bak, not the
            # queue -- the next run loads its content.
            try:
                parse_queue(previous)
            except ValueError:
                raise ValueError("Queue became invalid; refusing publication") from None
            raise ValueError("Queue changed during the scan (another writer published); "
                             "refusing publication")
        if not preserve_previous(queue_path, previous):
            raise ValueError("Queue became invalid; refusing publication")
        rotated = True
    elif queue_existed:
        raise FileNotFoundError("Queue loaded at start vanished during the scan; "
                                "refusing publication")
    elif os.path.exists(queue_path + ".bak"):
        raise FileNotFoundError("Queue vanished beside its .bak; refusing publication")
    # else: fresh seat (load_or_bootstrap_queue) -- nothing to rotate.
    # Publish a complete file by replacement: an interrupted write must not
    # truncate the previous queue (the 0-byte file of 23/11 is exactly that).
    publish_text(queue_path, json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    print("\nfile ecrite: %s (%d grains, %d findings, %s)"
          % (queue_path, len(grains), total,
             "precedent conserve en .bak" if rotated else "siege neuf, aucun precedent"))


if __name__ == "__main__":
    # #5993: a cp1252 console/pipe cannot encode non-ASCII in ensure_ascii=False
    # JSON (e.g. U+21D2); force UTF-8 here, at CLI entry only, so importing
    # this module leaves the caller's streams untouched.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()
