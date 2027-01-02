#!/usr/bin/env python3
"""check-degraded-escalations.py — la sonnerie d'une escalade « environnement degrade » (#4517).

Le 2026-11-01 au 2026-11-03, une lane a contourne un MCP qu'elle croyait mort
pendant deux jours, et l'a presente comme un travail normal. Le MCP repondait en
1,18 s (sonde #4518) : la cause n'etait pas la panne, c'etait l'absence
d'instrument. La regle « reparer, jamais contourner » existait deja ; elle n'a
pas mordu parce que rien ne bornait le temps qu'une lane peut passer dans un
environnement degrade **en silence**.

Cet organe porte l'echeance a la place de la memoire de l'agent qui a poste
l'escalade. Il lit les dashboards, trouve les escalades `[DEGRADED]`, calcule
pour chacune une echeance (2 cycles par defaut), et dit si la sonnerie est due :

    [DEGRADED] poste a T  ->  echeance T + cycles * cycle_hours
    [REPAIRED] de la MEME lane apres T  ->  escalade close
    echeance passee sans [REPAIRED]     ->  SONNERIE DUE

#4746 : un `[REPAIRED]` peut NOMMER son escalade (messageId, reference
d'issue presente dans son corps, ou heure de pose `HH:MMZ`) — il ne ferme
alors QUE celle-la. Sans portee il reste une declaration de LANE et ferme
toutes les precedentes ; l'organe l'imprime quand c'est plus d'une.

Un `[DONE]` ne ferme jamais une escalade : c'est exactement la « sortie degradee
consacree » que le mandat interdit. Seul `[REPAIRED]` ferme.

Codes de sortie (un automate peut lire le code seul) :
    0   aucune escalade `[DEGRADED]` dans la fenetre lue
    3   escalade(s) ouverte(s), aucune echeance depassee  (mecanisme exerce, rien a sonner)
    2   au moins une echeance depassee sans `[REPAIRED]`  -> SONNERIE DUE
    1   erreur d'instrument (dashboards illisibles, miroir gele, ou --ring
        demande et non poste) ; AUSSI la mesure DEGRADEE : miroir lu comme
        source alors que PG etait configure (review #4519 point c), et —
        depuis #4650 — la lecture PAR DEFAUT sans bearer (le miroir implicite
        n'est plus ecrit depuis #4131 : l'organe dit qu'il ne sait pas au lieu
        de rendre un verdict sur une source morte)
    4   #5019 : une autre passe du MEME siege tient le verrou mono-observateur.
        Cette passe n'a RIEN mesure — ce n'est jamais un « 0 » sain, ni un 2
        deja sonne : l'automate relit la trace, ou attend le cycle suivant.

Sources, dans l'ordre (review #4519 point c) :
    1. --dashboard-file    rejeu d'un fichier precis (forensic) — pas de plafond
    2. STORE PG            meme transport que la sonnerie (MCP_PROXY_BEARER),
                           fenetre des 200 dernieres entrees par dashboard,
                           PLUS les archives de condensation recentes (#4643,
                           --archive-window-hours, defaut 48 h) ; la passe
                           d'archives est bornee par son TEMPS IMMOBILISE
                           (--archive-time-budget, defaut 900 s, #4661/#4951 —
                           une lecture qui rend du contenu ne consomme rien,
                           une lecture muette consomme sa duree) et par un
                           plafond mural de secours (--archive-hard-ceiling,
                           defaut 3600 s) : au-dela, archives restantes
                           sautees et signalees, sortie 1
    3. miroir G:           repli seulement, et seulement vers un repertoire
                           EXPLICITE (--dashboard-dir) ou avec bearer ; la
                           lecture par defaut sans bearer est DEGRADEE (sortie
                           1, #4650) car le miroir n'est plus ecrit depuis
                           #4131. Plafond de fraicheur : la plus recente entree
                           doit dater de moins d'un cycle

#4643 — la condensation ne doit plus aveugler l'organe. Elle retire les messages
du vif sur les DEUX surfaces (miroir G: vers dashboards/archive/, store PG :
compteur 47 -> 12 mesure le 11/11), ce qui jouait dans les deux sens : un
`[REPAIRED]` consomme par une condensation entre deux passages d'organe etait
definitivement invisible (sonnerie ASK-USER RECURRENTE apres une reparation
documentee — cas du 10/11 : [REPAIRED] 17:32Z archive a 21:00Z, sonnerie
23:54Z, 6 h 22 apres la reparation), et une ESCALADE archivee quittait le champ
sans jamais sonner (faux negatif — cas du 03/11). La condensation POSE une
archive des messages retires (`read_archive` la sert depuis les fichiers .md
ecrits sur l'hote RSM ; en PG, `archived_at` passe non-NULL) : le lecteur store
lit donc AUSSI les archives creees dans la fenetre. Un message crossPoste (global +
machine + workspace) porte le meme auteur et le meme horodatage partout : les
declarations se dedoublonnent sur (lane, poste).

Usage :
    python check-degraded-escalations.py                       # commande canonique : lit le store PG
                                                               # (bearer : --ring-bearer, MCP_PROXY_BEARER,
                                                               #  puis le fichier designe par --env-file /
                                                               #  ORGAN_ENV_FILE (process, puis registre
                                                               #  HKCU\\Environment) / ~/.roo-state-manager/
                                                               #  stall-detector.env — #4901)
    python check-degraded-escalations.py --author myia-po-2028:roo-extensions
                                                               # lane qui a fait la passe ET signe la
                                                               # sonnerie : ARGUMENT EXPLICITE, jamais
                                                               # deduit du repertoire courant (#5232)
    python check-degraded-escalations.py --force                # passe neuve, meme si une passe complete
                                                               # du siege date de moins de 24 h (#5232)
    python check-degraded-escalations.py --cycles 2 --cycle-hours 12
    python check-degraded-escalations.py --json
    python check-degraded-escalations.py --ring                # poste ASK-USER sur le dashboard global :
                                                               # resume + escalades reparables, un seul
                                                               # message sous le seuil de decoupage du
                                                               # dashboard (4096 octets) ; le range a
                                                               # part y est compte par classe ; la liste
                                                               # detaillee reste sur la sortie de l'organe
                                                               # (--json : une entree par escalade)
    python check-degraded-escalations.py --dashboard-file <copie.md>   # rejeu hors store
    python check-degraded-escalations.py --env-file <chemin>   # autre fichier CLE=valeur (vide = aucun)
    python check-degraded-escalations.py --selftest

#5232 (volet seat-pass) — une passe complete par siege et par 24 h. L'organe
retient le resultat de la derniere passe COMPLETE (magasin PG, aucun --lane, aucune
erreur) dans un fichier a cote de son verrou de siege. Une passe demandee moins de
24 h apres rend ce resultat SANS lire le magasin : en-tete, pied de sortie et ligne
stderr disent l'heure de la mesure, la lane qui l'a faite et le code de sortie —
un resultat en memoire ne passe jamais pour une mesure du moment. `--force` refait
une passe neuve (coordinateur, ou apres une reparation). `--ring` n'est servi par
la memoire que si la passe stockee a deja traite la sonnerie ; sinon la passe est
refaite. Le rejeu, le filtre et une mesure degradee ne lisent ni n'ecrivent cette
memoire.

Plafond dit explicitement : l'organe ne voit que les escalades **postees**. Une
lane qui n'escalade pas reste invisible — c'est pourquoi le mandat exige
l'escalade immediate, et pourquoi la sonde de siege (#4518) existe : elle rend
le degre de degradation visible sans attendre la bonne volonte de la lane.
La sonnerie, elle, n'est pas prouvee ici : l'append est best-effort, et un
`--ring` qui echoue sort en 1 plutot que de simuler un succes.
"""

import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

# #4901 : present uniquement sous Windows — le repli lecture-seule du pointeur
# de siege dans HKCU\Environment en a besoin (read_hkcu_env_pointer).
try:
    import winreg
except ImportError:
    winreg = None

DEFAULT_SHARED = Path("G:/Mon Drive/Synchronisation/RooSync/.shared-state")
DEFAULT_CYCLES = 2
# #5444 : le cycle suit celui des EXECUTEURS de la flotte (deux passes
# par jour, 10 h puis 14 h d'ecart, 12 h en moyenne), en un seul
# defaut pour toutes les lanes — argument et prix dans la reference (Defauts).
DEFAULT_CYCLE_HOURS = 12.0
# #4643 : fenetre de lecture des archives de condensation (heures). 48 h
# couvre l'horizon reel d'une escalade saine (2 cycles d'echeance + la
# re-sonnerie quotidienne de build_ring_id) ; 0 desactive la lecture.
DEFAULT_ARCHIVE_WINDOW_HOURS = 48.0
# #4661 -> #4951 : budget du temps IMMOBILISE de la passe d'archives
# (secondes). #4661 bornait la passe par son temps MURAL TOTAL ; sur un siege
# a proxy distant, une passe SAINE depasse ce plafond — 765 lectures,
# p50 1141 ms, p95 1844 ms relevees sur po-2026:CoursIA-3 le 27/11 (873 s au
# p50, 1411 s si tout tombe au p95) — donc le budget sautait des archives
# d'une passe qui PROGRESSAIT : l'organe rendait exit 1 (mesure partielle) et
# la sonnerie etait annulee A CHAQUE CYCLE. Le remede au blocage etait devenu
# le blocage (#4951).
#
# La passe doit distinguer « ca progresse lentement » de « ca n'avance plus » :
#   - une lecture `read_archive` qui REND du contenu ne consomme RIEN, quelle
#     que soit sa duree — une passe saine et lente ne saute rien ;
#   - une lecture qui ne rend RIEN (transport muet) consomme sa duree reelle,
#     relance comprise — la passe BLOQUEE de #4661 (68 timeouts read_archive de
#     10 s SEQUENTIELS, 929 s au total sur un G: gele en profondeur) reste
#     bornee.
# Au-dela, les archives restantes sont sautees et signalees (fenetre
# partiellement aveugle -> erreur d'instrument -> sortie 1 par le fail-closed
# existant) ; les lectures VIVANTES des dashboards restants continuent.
# 0 ou negatif = illimite (comportement d'avant #4661).
# 900 s couvre encore la mesure #4661 en temps immobile ; dans le cas muet,
# chaque archive morte coute deux tentatives (timeout + relance a
# STORE_READ_RETRY_TIMEOUT_S), donc le budget s'epuise en moins de lectures
# qu'avant — chaque lecture morte portait deja sa propre erreur.
DEFAULT_ARCHIVE_TIME_BUDGET_S = 900.0
# #4951 : plafond MURAL de dernier recours de la passe d'archives (secondes).
# Il ne sert QU'A garantir qu'une passe finit : une passe qui progresse mais
# dont chaque lecture est lente (transport qui repond en 10 s au lieu de
# 30 ms) n'a pas de temps immobile a opposer, et resterait sinon sans borne.
# 3600 s = 2,6x le pire cas mesure sur un siege a proxy distant quand TOUTES
# les lectures tombent au p95 (1411 s) : il ne juge jamais une passe lente,
# et une passe qui l'atteint est un store qui ne repond plus vraiment.
# 0 ou negatif = pas de plafond mural (seul le temps immobile borne).
DEFAULT_ARCHIVE_HARD_CEILING_S = 3600.0
# #4643 -> #4729 : relance d'une lecture MUETTE (le transport rend None —
# timeout client sporadique ; 5 releves #4643 sur des archives saines de
# 32-39 Ko). #4729 generalise la relance a TOUTES les lectures du store :
# le listing initial et les lectures vivantes tombaient aussi sous charge
# flotte (ai-01 12:02Z 14/11 : « store PG injoignable — The read operation
# timed out » alors que le store repondait aux appends MCP de la meme
# fenetre — le defaut est la lecture, pas la source). Un rejet serveur
# isError ne se relance PAS : deterministe (7 ms mesures post-gel,
# c.6823202164 — les ~35 s venaient du gel de G:, pas du rejet).
STORE_READ_RETRY_TIMEOUT_S = 45.0
# 2e relance ESPACEE (escalade `web2-degraded-organ-20261125`, mesures
# 25/11) : la relance unique ci-dessus ne suffit pas quand le mur est cote
# SERVEUR et dure une minute. Chaque appel ouvre une session MCP neuve
# (`initialize` par appel, aucun reuse de connexion) : une lecture muette a
# travers premier essai ET relance n'est donc pas une session cliente figee,
# mais une panne de la source — elle se rattrape en ESPACANT, pas en
# insistant, et insister en continu ne fait que consommer le budget.
# Mesures : web2 25/11 20:2xZ, 2 muets `tools-call` a travers 10 s puis 45 s,
# le MEME fichier relu 3/3 en 213-240 ms deux minutes plus tard (sonde
# `.tmp/probe-archive-read-c207.py`, chemin exact de l'organe) ; ai-01
# 18/11, deux archives muettes a travers essai + relance, servies en 154 ms
# juste apres ; po-2027, 2 relances sur 7 recuperees. Les runs COMPLETS
# (web2 25/11 : c.205, c.206) sont ceux ou la fenetre de panne tombe entre
# deux lectures — la relance espacee transforme une partie de ces fenetres
# en recuperations.
# Cout borne : la pause ET l'essai sont comptes dans un budget GLOBAL de
# passe ; au-dela, plus aucune 2e relance (chaque lecture reste mesuree et
# une mesure partielle reste un exit 1 honnete, #4796). Le budget
# d'archives (#4661, 900 s pour une passe saine a 669 s) reste le plafond
# dur : ce budget-ci vit DESSOUS.
# 0 ou negatif = 2e relance desactivee (comportement d'avant).
STORE_SECOND_RETRY_PAUSE_S = 30.0
STORE_SECOND_RETRY_TIMEOUT_S = 10.0
STORE_SECOND_RETRY_BUDGET_S = 150.0
# La SONNERIE est le SEUL appel de la passe qui ECRIT dans le store : toutes
# les autres lectures sont bornees par `--ring-timeout` (10 s). Partager cette
# borne avec l'ecriture etait un defaut de conception.
# Ce qui est MESURE (03/12) : lecture po-2025, 870 appels, max 5,5 s, ZERO
# au-dela de 10 s ; sur un store sain, un append de dashboard mesure UNE fois
# par lane : 2,4 s (PG 838 ms) et 3,4 s (ecriture 2,8 s, PG 1,07 s) ;
# po-2027, 14 timeouts sur sa passe `--ring` ; po-2025 19:40Z, 2 timeouts
# `tools-call` a 10 010 ms et 10 128 ms — puis la passe n'a rendu AUCUN code
# (ni 1 ni 2) : l'organe n'a que 0/1/2/3/4 (lu dans le code) et le -1 observe
# par un pair ne peut venir que d'un arret EXTERNE. Mesure sur ce siege : un
# python arrete par Stop-Process porte le code Windows 0xFFFFFFFF, que
# PowerShell lit -1 ; le harnais du pair affichait 255, bash/MSYS ici 127 —
# le rendu numerique depend du lecteur, le CODE, lui, est 0xFFFFFFFF.
# Ce que l'arret a interrompu n'est PAS etabli : le journal ne dit pas si la
# sonnerie etait partie.
# Ce qui est RAPPORTE (maintenance-46, premiere main sur ce siege, 30/10, PG
# de flotte mort ; NON retrouve dans les journaux locaux) : UN append de
# dashboard a dure 670 832 ms (11 min 13 s) et a RENDU — `writeMs` 102 810,
# `pgPrimaryWriteMs` 46 529, `storeVerifyMs` 30 274 (champs de
# `WriteStageTimings`, dashboard.ts). C'est la seule ecriture LENTE mesuree
# sur ce siege : une borne a 90 s l'aurait coupee, alors qu'elle aboutit.
DEFAULT_RING_TIMEOUT_S = 10.0
# Seule ecriture lente mesuree (ci-dessus). 900 s est un CHOIX place
# AU-DESSUS de cette mesure, pas une mesure : une ecriture plus lente reste
# coupee — mais le rapport (sorti AVANT la tentative) porte la dette, et
# l'echec de sonnerie sort 1 avec le compte des echeances dues.
MEASURED_SLOWEST_APPEND_S = 670.832
DEFAULT_RING_WRITE_TIMEOUT_S = 900.0


def usable_bound(value, default, flag):
    """Une borne NON exploitable retombe sur son defaut, et le dit.

    `argparse` accepte `--ring-timeout 0` (coupe toute reponse), `-5`
    (illisible pour le transport) et `nan`/`inf` (aucune borne du tout) :
    trois valeurs qui ne bornent rien de ce qu'elles pretendent borner.
    `parser.error` est INTERDIT ici : son code de sortie (2) est celui de
    « echeance due » — l'organe ne sort qu'en 0/1/2/3/4 et le contrat de
    code ne doit pas s'ouvrir sur une faute de frappe. On clampe donc, et
    le WARNING va sur stderr (jamais sur stdout : le JSON y vit).
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = float("nan")
    if not math.isfinite(number) or number <= 0:
        print(f"WARNING: {flag} {value!r} n'est pas une borne exploitable "
              f"(finie et > 0) — defaut {default:g} s applique",
              file=sys.stderr)
        return float(default)
    return number
# #4729 (piste 2) : seuil SLOW de la telemetrie de lecture. Distinguer
# « store lent » de « store mort » par des CHIFFRES (p50/p95/max), pas
# seulement OK/FAILED : la lenteur est le signal precoce du timeout sous
# charge. 5 s = la moitie du timeout par defaut : au-dela, la lecture
# suivante peut echouer.
SLOW_READ_S = 5.0
# #4643 : signature du rejet d'une coque vide par read_archive (dashboard.ts,
# « Format archive invalide: frontmatter manquant dans ... ») — rejet isError
# dont le transport rend le texte (opt-in return_rejected_text). Une coque de
# 0 octet n'a jamais porte de messages (mesure ai-01 12/11 : 5 coques vides
# sur G: ; le writer corrige temp+rename n'en pose plus).
# #4796 : la premisse « coque vide » ne se prouve PAS depuis un siege — le
# meme rejet a servi une archive PLEINE de 18 messages mal hydratee par
# DriveFS (po-2024 16/11 : placeholder lu vide, exit 2 fantome sur deux runs
# propres ; la meme archive se lisait normalement depuis ai-01). Dans la
# fenetre lue, ce rejet vaut donc LECTURE PARTIELLE (erreur d'instrument,
# exit 1) ; il ne reste un WARN que hors fenetre (seconde passe), ou la
# coque ne peut plus masquer une fermeture de la fenetre.
ARCHIVE_HUSK_SIGNATURE = "frontmatter manquant"

# c.458 (26/11, po-2024) : une TROISIEME issue, distincte de la coque. Le nom
# vient du listing, le fichier n'existe pas sur le miroir de CE siege : le
# serveur rend `success:false` + `message: "Archive '<nom>' introuvable"`
# (dashboard.ts, branche ENOENT). Mesure po-2024 : sur 9 lots de condensation
# de `workspace-roo-extensions` en 30 h, 2 fichiers seulement sur le miroir G:
# local, les 7 autres presents en PG — la condensation ecrit le .md sur le
# siege qui la fait, `read_archive` ne lit que le miroir local. Cette classe ne
# dit RIEN de la sante du transport : l'imputer a « lecture sans contenu » (ou
# perdre le motif faute de lire `message`) envoie les sieges reparer un
# transport sain. Elle reste une LECTURE PARTIELLE (exit 1, sonnerie annulee) :
# l'escalade archivee dans ce lot est invisible d'ici.
ARCHIVE_ABSENT_SIGNATURE = "introuvable"

# #4981 (ai-01, 28/11) : le fichier EST la, son contenu n'est pas servi (stat
# et ouverture ok, lecture ENOENT). Le serveur garde la tete « introuvable »
# et ajoute cette note (jsboige-mcp-servers#1983, ARCHIVE_UNREADABLE_NOTE de
# dashboard.ts) : a tester AVANT la signature d'absence, qu'elle contient.
ARCHIVE_UNREADABLE_SIGNATURE = "illisible sur ce siège"

# #4981 (web1, 29/11) : un « introuvable » peut reposer sur une FENETRE PG
# PARTIELLE. `read_archive` sert deja depuis PG quand le fichier manque au
# miroir (dashboard.ts, readArchiveFromPg) ; il ne rend « introuvable » que si
# PG ne tient pas le lot — ou n'a pas repondu sur CETTE lecture. Le serveur le
# dit (archiveGapNote) : « FENÊTRE PARTIELLE » (`pgArchiveWindow: timeout |
# error`) quand PG s'est tu, « FENÊTRE LOCALE » quand le siege n'a pas de
# capacite PG. La classe a ete mesuree TRANSITOIRE sur web1 (29/11) : exit 1
# vers 01:18Z, la meme archive servie par PG a 01:39Z, passe complete au
# cycle suivant.
# Or l'organe ne relancait que sur un transport MUET (`result is None`) : cette
# reponse est une reponse VALIDE, classee « ABSENTE du miroir, transport non
# en cause » sans relance — une lecture sur ~1 150 annulait la sonnerie, et le
# libelle envoyait chercher une absence que le serveur n'avait pas etablie.
# La note porte un E circonflexe (U+00CA) ; une sortie console cp1252 le perd
# (« FENETRE »). La signature evite donc la lettre : elle tient sous les deux.
# `FENETRE LOCALE` (siege sans capacite PG) ne porte PAS cette note et n'est
# pas transitoire : relancer ne change rien, classement d'aujourd'hui conserve.
ARCHIVE_PG_GAP_SIGNATURE = "tre partielle"

# #4981 : fenetres PG declarees par un LISTING d'archives
# (`pgArchiveWindow`, dashboard.ts:12954) dont l'echec est TRANSITOIRE — PG
# muet sur CE listing, les lots servis par PG ne sont pas listes. Symetrie
# exacte de ARCHIVE_PG_GAP_SIGNATURE, cote listing : la lecture relancait sa
# fenetre (#5004), le listing non, et une liste de noms partielle se lisait
# « fenetre complete » (fail-open, web1 constat 1 du 29/11). 'no-url' n'y est
# pas : siege sans capacite PG, deterministe — relancer ne change rien.
ARCHIVE_PG_WINDOW_TRANSIENT = ("timeout", "error")

# #4981 (web1, constat 3 du 29/11) : le serveur EMPILE ses notes en queue du
# message (« ... introuvable [fichier liste mais illisible ...] [FENÊTRE
# PARTIELLE ...] », dashboard.ts). Un extrait `detail[:120]` les coupait et le
# libelle taisait un silence de PG. Debut de note : « [FEN » (FENÊTRE, ou
# FENETRE apres une console cp1252), « [fichier list », « [<n> lots PG ».
ARCHIVE_NOTE_START = re.compile(r" \[(?:FEN|fichier list|\d+ lots PG)")


def archive_detail_excerpt(detail, head=120, notes_max=400):
    """Extrait d'un motif serveur pour un libelle : la tete (`head`
    caracteres au plus), puis les notes du serveur, jamais coupees par la
    tete (#4981, constat 3). Sans note : la tete seule, comme avant."""
    text = str(detail)
    match = ARCHIVE_NOTE_START.search(text)
    if match is None:
        return text[:head]
    start = match.start()
    lead = text[:start] if start <= head else text[:head] + " [...]"
    return lead + text[start:start + notes_max]


def archive_husk_pg_gap_is_transient(detail):
    """#4981 (web1, constat 2 du 29/11) : une coque (« frontmatter manquant »)
    qui porte la note « FENÊTRE PARTIELLE » n'est pas une coque etablie.

    Le serveur ne colle la note a la coque que s'il a cherche le lot dans PG
    et que PG s'est tu sur CETTE lecture (ArchiveHuskError + archiveGapNote,
    dashboard.ts) : le fichier local est vide ou non hydrate, le lot peut
    exister dans PG. Hors fenetre, la coque etablie reste un WARN ; celle-ci
    se relance une fois, puis compte comme mesure partielle — meme contrat
    que l'« introuvable » a fenetre partielle (#5004).
    """
    lowered = str(detail).lower()
    return (ARCHIVE_HUSK_SIGNATURE in lowered
            and ARCHIVE_PG_GAP_SIGNATURE in lowered)

# Entete d'un message intercom : `### [2026-11-03T12:51:09.673Z] myia-web1|roo-extensions`.
# Trois dieses + un horodatage ISO : la section Status utilise deux dieses et ne
# peut pas matcher.
ENTRY_RE = re.compile(r"^### \[(?P<ts>\d{4}-\d{2}-\d{2}T[^\]]+)\] (?P<lane>\S+)\s*$", re.M)
# Ligne `[tags: ...]` : ancree en debut de ligne, la fin n'est PAS exigee
# (review ai-01 04/11 — `\s*$` laissait passer une ligne suivie d'un
# commentaire ou d'un espace, et le tag disparaissait en silence).
TAGS_RE = re.compile(r"^\[tags:\s*(?P<tags>[^\]]*)\]", re.M)
# Metadonnees de tete qu'un dashboard serialise place AVANT le corps
# (`[msg: id]`, `[reply-to: ...]`, `[ack: ...]`, `[tags: ...]`).
META_LINE_RE = re.compile(r"^\[(?:msg|reply-to|ack|tags):[^\]]*\]$")
# Entete « proche » : seuls les crochets HORODATES comptent (review ai-01 04/11).
NEAR_HEADER_RE = re.compile(r"^\s{0,3}#{1,6}\s*\[\d{4}-\d{2}-\d{2}T[^\]\n]*\]\s*\S+\s*$")
# Frontiere de mot obligatoire : `[DEGRADED-FIXED]` n'est pas `[DEGRADED]`.
DEGRADED_RE = re.compile(r"\[DEGRADED\](?![A-Za-z0-9_-])")
REPAIRED_RE = re.compile(r"\[REPAIRED\](?![A-Za-z0-9_-])")
# #4746 / #5874 : portee OPTIONNELLE d'un `[REPAIRED]`. La ligne dediee
# `scope: <valeur>` ou `portée: <valeur>` prime ; a defaut, une portee a
# cible reconnue immediatement apres le jeton est lue. La prose reste exclue :
# la lire re-scopait retroactivement des reparations de lane. Trois formes
# de valeur NOMMENT une escalade : une reference d'issue presente dans le
# corps de l'escalade (`#4741`), son heure de POSE `HH:MMZ`, ou son messageId
# (par correspondance avec l'id d'une escalade — voir `repair_names`). Sans
# marqueur : declaration de LANE, comportement d'origine. Indentation max
# 3 espaces : une ligne `scope:` dans un bloc indente n'est pas un marqueur.
SCOPE_MARKER_RE = re.compile(
    r"^[ \t]{0,3}(?:scope|port(?:ée|ee))[ \t]*:[ \t]*(?P<value>\S[^\r\n]*?)[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE)
# Bornes de chiffres sur la reference : `#47410` n'est pas `#4741` (meme
# piege que `#109` / `#1091`). Le lookbehind du motif d'heure rejette les
# `HH:MMZ` qui sont en fait les SECONDES d'un horodatage ISO : `...T08:00:00Z`
# contient `00:00Z`, et sans lui une valeur de marqueur citant un ISO
# nommerait une escalade postee a 00:00 (mesure en ecrivant le test). Les
# deux motifs ne s'appliquent qu'a la VALEUR du marqueur, jamais a la prose.
ISSUE_REF_RE = re.compile(r"(?<![0-9])#[0-9]{2,}(?![0-9])")
SCOPE_TIME_RE = re.compile(
    r"(?<![0-9:])([01][0-9]|2[0-3]):([0-5][0-9])Z(?![0-9A-Za-z_:])")
# Un id de message plus court que cela n'est pas un marqueur de portee : le
# reconnaitre par sous-chaine ferait matcher du texte ordinaire.
SCOPED_ID_MIN_CHARS = 8
# Une portee ecrite AVEC des secondes (`15:24:54Z`) n'est pas lue par
# `SCOPE_TIME_RE`, et le contrat reste `HH:MMZ` : une seule forme, sans
# ambiguite. Cas mesure po-2025:claudish 03/12 : escalade POSEE a
# 15:24:54.762Z, portee `15:24:54Z`, meme minute — rien ne matche (`15:24`
# est suivi de `:`, `24:54Z` est precede de `:`), donc rien n'est ferme, et
# le WARN listait la pose en ISO complet : la forme meme que la lane
# recopiait. Le motif sert au WARN pour le DIRE.
SCOPE_WITH_SECONDS_RE = re.compile(r"(?<![0-9:])[0-2][0-9]:[0-5][0-9]:[0-5][0-9]")
# #5756 : detecte les marqueurs hors ligne pour les statistiques et WARN.
# Depuis #5874, une portee immediate avec cible reconnue est lue ; les autres
# restent non lues, notamment les citations dans une phrase. Une valeur est
# exigee : une prose qui dit « portee » sans valeur n'est pas une portee.
SCOPE_INLINE_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:scope|port(?:ée|ee))\s*:\s*(?P<value>\S[^\n]*?)\s*$",
    re.IGNORECASE)
# #5756 (review rx#5816, 25/12) : une portee SEULE sur sa ligne, mais
# DERNIERE d'une decoration que `SCOPE_MARKER_RE` refuse — indentation de
# 4 espaces et plus, puce de liste, chevron de citation, code en ligne,
# emphase autour du mot — n'est pas lue non plus. Ces formes sont VOULUES
# (une portee qu'on a cherche a ecrire) : elles sont comptees a part
# (« seule sur sa ligne, decoree »), jamais confondues avec une citation.
SCOPE_DECORATED_LINE_RE = re.compile(
    r"^[ \t>*+\-`_]*(?:scope|port(?:ée|ee))\s*[*_`]*\s*:\s*[*_`]*\s*"
    r"(?P<value>\S[^\n]*?)[*_`\s]*$",
    re.IGNORECASE)
# #5178 : la forme attendue d'une mesure relevee APRES le geste, une ligne :
# `mesure a <heure UTC> : <valeur>`. Sa presence ne change rien ; son absence
# est un avertissement — la fermeture reste acceptee, rien n'est rouvert.
# La lecture accepte les DEUX ecritures de l'heure — l'instant ISO complet et
# l'heure seule `HH:MMZ` (la forme que la PORTEE apprend a la lane) — et les
# DEUX orthographes du mot : `mesure`, `mesuré`, `mesurée` (review ms#5816,
# 25/12 : une lane qui obeit mot pour mot a l'avertissement etait avertie au
# passage suivant, sa mesure n'etant pas lue).
MESURE_RE = re.compile(
    r"mesur[ée]e?\s*[àa]\s*"
    r"(?P<time>"
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z"
    r"|[0-2][0-9]:[0-5][0-9]\s*(?:Z|UTC)"
    r")"
    r"\s*:\s*(?P<value>\S[^\n]*)",
    re.IGNORECASE)
# #5178 (a) : la date d'ANNONCE de la forme. Les fermetures anterieures ne
# mesurent PAS l'adoption de la forme : elle n'existait pas quand elles ont
# ete ecrites (decision ai-01 sur #5178, 23/12 01:32Z — le GO suspendu a
# 03:15Z, retabli a 07:45Z sans changement de forme). Cette date borne les
# LIGNES d'avertissement ; le COMPTEUR garde le total.
MEASURE_FORM_ANNOUNCED = datetime(2026, 12, 23, 1, 32, tzinfo=timezone.utc)
MEASURE_FORM_ANNOUNCED_DATE = "2026-12-23"
# #5016 (c) : les formes qui RESSEMBLENT a une cible de portee sans en etre
# une — la valeur du marqueur n'est pas vide, elle est mal ecrite.
SCOPE_BAD_TARGET_RES = (
    # heure hors bornes : `25:00Z` n'est pas une heure de pose.
    re.compile(r"(?<![0-9:])(?:2[4-9]|[3-9][0-9]):[0-5][0-9]Z(?![0-9A-Za-z_:])"),
    # `HH:MM` sans son `Z`.
    re.compile(r"(?<![0-9:])(?:[01][0-9]|2[0-3]):[0-5][0-9](?![0-9A-Za-z_:])"),
    # l'instant ISO complet — la forme que la lane recopiait (cas po-2028).
    re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z"),
)
SCOPE_BAD_REF_RE = re.compile(r"(?<![0-9A-Za-z])#[0-9](?![0-9])")
# Un jeton qui a la FORME d'un messageId : 8 caracteres et plus (meme plancher
# que `SCOPED_ID_MIN_CHARS`), au moins une lettre ET un chiffre — un mot de
# prose n'en a pas.
SCOPE_ID_LIKE_RE = re.compile(r"[A-Za-z0-9_-]{8,}")


def scope_form(pose):
    """`HH:MMZ` — la seule forme d'heure que `SCOPE_TIME_RE` lise — pour un
    instant de pose rendu par `readable_lane_escalations` (ISO : la heure
    commence au 12e caractere)."""
    return f"{pose[11:16]}Z"
# Ligne `[msg: id]` posee en tete par le miroir (meme enveloppe que
# `META_LINE_RE`) : elle porte le messageId que la portee #4746 peut citer.
MSG_ID_RE = re.compile(r"^\[msg:\s*(?P<id>[^\]\n]+?)\s*\]$", re.M)
# Les deux tokens, pour l'assainissement du texte de la sonnerie (review
# #4519 point b : la sonnerie ne doit porter AUCUN token de declaration --
# sinon son propre post se lit comme la reparation de l'escalade qu'elle sonne).
DECLARATION_TOKEN_RE = re.compile(r"\[(DEGRADED|REPAIRED)\](?![A-Za-z0-9_-])")
# Tag porte par la sonnerie elle-meme (tags ASK-USER + DEGRADED-ESCALATION) :
# une entree qui le porte n'est jamais une declaration ni une reparation.
RING_TAG = "degraded-escalation"
# Nom d'un fichier d'archive de condensation (#4643) :
# `workspace-roo-extensions-2026-11-10T21-00-47.md` — l'horodatage du nom est
# l'instant de la condensation (les millisecondes ne sont pas ecrites).
# #4804 : la famille `-fallback` (dashboard.ts l.6864 ecrit
# `<key>-<dateStr>-fallback.md`, passe de secours de la condensation ;
# 38 archives en 14 jours, census c.5852733240) porte le MEME horodatage —
# le serveur la date deja (countRecentFallbackArchives, dashboard.ts
# l.6777). Non datee ici, une `-fallback` restait « de la fenetre » a vie
# (exit 1 a chaque passage sur un placeholder DriveFS) et la seconde passe
# l'ignorait : le suffixe fait donc partie du nom datable.
ARCHIVE_NAME_TS_RE = re.compile(
    r"-(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})(?:-fallback)?\.md$")
# #4730 (decision user 14/11/2026, RX160 (a)) : un defaut CONNU de l'hote --
# le harnais Claude Code lui-meme, pas un MCP d'une lane -- ne se repare par
# aucune lane. Il reste une escalade comme les autres (ouverte, due, jamais
# close sans `[REPAIRED]`) ; la sonnerie le range seulement A PART pour qu'il
# ne noie pas les pannes reparables. `markers` = groupes de vocables : un mot
# de CHAQUE groupe doit etre present pour reconnaitre le defaut decrit SANS
# son numero d'issue. Ajouter une entree exige une PR citant l'issue du defaut
# de l'hote.
KNOWN_HOST_DEFECTS = (
    {"ref": "#3345",
     "label": "defaut connu de Claude Code : worktree d'isolation des sous-agents refuse",
     "markers": (("worktree",), ("refus",),
                 ("isolation", "sous-agent", "subagent"))},
)


def parse_ts(text):
    """ISO-8601 -> datetime UTC. Tolere le suffixe `Z` et les fractions."""
    cleaned = text.strip().replace("Z", "+00:00")
    stamp = datetime.fromisoformat(cleaned)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def tags_from_text(text):
    """Tags portes par une ligne `[tags: ...]` du CORPS, en minuscules.

    Une seule definition, partagee par les deux chemins de lecture (miroir et
    store JSON). C'est l'invariant qui compte, et il est structurel : le MEME
    corps doit rendre les MEMES tags quelle que soit la surface qui l'a servi.
    Deux motifs divergents rouvriraient exactement le trou de SHOULD-2 -- une
    forme declaree sur un chemin et muette sur l'autre (review ai-01 04/11).
    """
    match = TAGS_RE.search(text or "")
    if not match:
        return set()
    return {t.strip().lower() for t in match.group("tags").split(",") if t.strip()}


def parse_entries(text):
    """Decoupe un dashboard en messages intercom, dans l'ordre du fichier.

    Chaque entree : {ts, lane, tags:set, body}. Un fichier sans aucun entete
    intercom rend une liste vide — l'appelant le signale comme une lecture
    sans matiere, jamais comme un « rien a signaler » silencieux.
    """
    entries = []
    cur = None
    for line in text.splitlines():
        match = ENTRY_RE.match(line)
        if match:
            if cur is not None:
                entries.append(cur)
            cur = {"ts": parse_ts(match.group("ts")),
                   "lane": match.group("lane"),
                   "lines": []}
            continue
        if cur is not None:
            cur["lines"].append(line)
    if cur is not None:
        entries.append(cur)

    for entry in entries:
        entry["body"] = "\n".join(entry.pop("lines"))
        entry["tags"] = tags_from_text(entry["body"])
        # #4746 : le miroir serialise `[msg: id]` en tete — c'est le messageId
        # qu'une portee de `[REPAIRED]` peut citer.
        identifier = MSG_ID_RE.search(entry["body"])
        entry["id"] = identifier.group("id") if identifier else None
    return entries


def declaration_text(body):
    """Corps prive des lignes de metadonnees de tete et des lignes vides.

    Le miroir serialise `[msg: id]` AVANT le corps (`dashboard.ts:2899`) : sans
    ce depouillement, une declaration posee en premier token (`[DEGRADED] mcp
    muet`) n'etait jamais vue par le chemin miroir (review ai-01 04/11, cas
    symetrique du MUST — meme cause, deux surfaces).
    """
    lines = body.splitlines()
    index = 0
    while index < len(lines):
        stripped = lines[index].strip()
        if stripped and not META_LINE_RE.match(stripped):
            break
        index += 1
    return "\n".join(lines[index:])


def is_declaration(entry, token_name, token_re):
    """Une DECLARATION, jamais une mention (review #4519 point a).

    Deux formes acceptees, toutes deux deliberées :
      - la ligne `[tags: ... token_name ...]` que les posts de production
        portent (TAGS_RE la parse deja) ;
      - le token en PREMIER token du corps (`[DEGRADED] mcp muet`) — premier
        token du corps UTILE, metadonnees de tete exclues.
    Un post qui CITE le token en plein prose -- la review qui le cite, le
    `[DONE]` qui l'explique -- n'est pas une declaration : detecter la mention
    ouvrait des escalades fantomes qui sonnaient le user pour rien (deux posts
    reels du 03/11, fixtures du selftest).
    """
    if RING_TAG in entry["tags"]:
        return False  # notre propre sonnerie n'est ni declaration ni reparation
    if token_name in entry["tags"]:
        return True
    return bool(token_re.match(declaration_text(entry["body"]).lstrip()))


def is_degraded(entry):
    return is_declaration(entry, "degraded", DEGRADED_RE)


def is_repaired(entry):
    return is_declaration(entry, "repaired", REPAIRED_RE)


def classify_known_host_defect(text):
    """Ref du defaut connu de l'hote decrit par `text`, sinon None (#4730).

    Deux formes, larges sur le VOCABULAIRE et bornees sur ce qu'elles exigent :
      - la citation de l'issue, avec frontiere de chiffre (`#33450` n'est pas
        `#3345` -- meme piege que `#109` / `#1091`) ;
      - la conjonction des marqueurs du defaut : une lane sous pression
        n'ecrit pas toujours le numero d'issue. "worktree nettoye" ne matche
        pas : la conjonction exige aussi un refus et isolation/sous-agent.
        "agent" seul n'est PAS un marqueur : un worktree sale refuse par
        `git worktree remove` dans un post qui nomme "l'agent" est une panne
        reparable (review ai-01 14/11).
    Insensible a la casse. A appliquer au corps ENTIER, jamais a l'extrait
    tronque (les marqueurs peuvent tomber apres le 160e caractere).
    """
    lowered = (text or "").lower()
    for defect in KNOWN_HOST_DEFECTS:
        ref = defect["ref"]
        if re.search(r"(?<![0-9])" + re.escape(ref) + r"(?![0-9])", lowered):
            return ref
    for defect in KNOWN_HOST_DEFECTS:
        if all(any(word in lowered for word in group)
               for group in defect["markers"]):
            return defect["ref"]
    return None


# #4729 (GO coordinateur 20/11, c.7032224803) : une escalade peut etre la
# panne de L'INSTRUMENT LUI-MEME -- l'organe du siege a rendu exit 1 (lecteur
# PG non configure, bearer absent du processus, miroir non autoritatif) et la
# lane a escalade CE fait. Un `[REPAIRED]` de lane ne la ferme pas tant que
# le lecteur manque ; le compteur principal ne doit compter que la dette de
# service. Le motif se lit sur le CODE -- la citation LITTERALE du code de
# sortie de l'organe ou de son script, avec la famille du lecteur -- jamais
# sur une prose qui raconterait un repli qui s'ouvre par sa propre chaine
# d'erreur. Deux chemins, tous deux conjonctifs :
#   - code de sortie cite + vocabulaire du lecteur (lecteur, bearer,
#     mcp_proxy, nom de l'organe, roosync_dashboard) ;
#   - nom de l'organe + vocabulaire du lecteur/store/miroir, code de sortie
#     non cite (post claudish reel : « ne lit pas PG ... miroir perime »).
# Frontiere de mot partout : « pg » dans chatgpt ne compte pas, « rc=1 »
# dans « rc=15 » non plus. Les marqueurs se lisent comme des GLOBALES a
# l'execution (jamais lies a la definition) : le mutant du selftest les
# vide et le temoin doit rougir.
READER_DEFECT_LABEL = "panne du lecteur de l'organe (exit 1)"
READER_DEFECT_EXIT_MARKERS = (
    "rc=1", "rc 1", "exit 1", "exit code 1", "code 1", "sortie 1",
    "retourne 1", "rend 1", "rendait 1",
)
# Vocabulaire de l'INSTRUMENT lui-meme. « lecteur » nu est retire (review
# ai-01 20/11) : « le lecteur de videos rend exit 1 » n'est pas notre panne ;
# seules les formes composees du label comptent, apostrophe droite ou
# typographique (les deux existent dans les posts reels).
READER_DEFECT_READER_MARKERS = (
    "lecteur de l'organe", "lecteur de l’organe", "bearer", "mcp_proxy",
    "check-degraded-escalations", "roosync_dashboard",
)
# Echec de LECTURE : code de sortie de l'instrument OU acte de lire rate.
# « lecture » nu n'est acceptable que dans le chemin B, ou il est deja
# accompagne du nom de l'organe ET d'un marqueur store.
READER_DEFECT_READ_FAILURE_MARKERS = READER_DEFECT_EXIT_MARKERS + (
    "ne lit pas", "pas lu", "non lu", "lecture", "store-absent",
)
# Chemin B : nom de l'organe + store + ECHEC DE LECTURE. Le nom de l'organe
# seul ne suffit JAMAIS (review ai-01 20/11) : « check-degraded-escalations
# a sonne 30 echeances » est un instrument sain, et « l'organe a detecte :
# PG down, export en echec » est une panne de SERVICE rapportee par un
# lecteur sain -- ni l'un ni l'autre ne sort du compteur principal.
READER_DEFECT_ORGAN_NAMES = ("check-degraded-escalations", "organe")
READER_DEFECT_STORE_MARKERS = ("pg", "store", "miroir")


def _marker_in(word, lowered):
    """Frontiere de mot alphanumerique : ni lettre ni chiffre autour.

    Le soulignement compte comme frontiere : `mcp_proxy` matche dans
    `MCP_PROXY_BEARER` (cle reellement citee par les posts).
    """
    pattern = r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])"
    return re.search(pattern, lowered) is not None


def classify_reader_defect(text):
    """Vrai si `text` decrit la panne du LECTEUR de l'organe lui-meme (#4729).

    A appliquer au corps ENTIER, comme classify_known_host_defect. Rend un
    bool (pas une ref d'issue) : contrairement au defaut connu de l'hote,
    la panne du lecteur SE REPARE -- remede du siege (variable ORGAN_ENV_FILE
    #4901, ou `--env-file`, vers le fichier qui porte deja le bearer), puis
    `[REPAIRED]` de la lane. Rangi
    a part veut donc dire « pas une dette de service », jamais « hors de
    portee de toute lane ».
    """
    lowered = (text or "").lower()
    if not lowered:
        return False
    reader = any(_marker_in(w, lowered) for w in READER_DEFECT_READER_MARKERS)
    if reader and any(_marker_in(w, lowered)
                      for w in READER_DEFECT_EXIT_MARKERS):
        return True
    organ = any(_marker_in(w, lowered) for w in READER_DEFECT_ORGAN_NAMES)
    store = any(_marker_in(w, lowered) for w in READER_DEFECT_STORE_MARKERS)
    failure = any(_marker_in(w, lowered)
                  for w in READER_DEFECT_READ_FAILURE_MARKERS)
    # Trois conjonctions : organ+store sans echec de lecture reste une
    # panne de service rapportee (review ai-01 20/11).
    return bool(organ and store and failure)


def degraded_declarations(ordered):
    """Declarations `[DEGRADED]` dedoublonnees sur (lane, poste), avec leur
    index dans `ordered`.

    #4643 : une declaration crossPostee existe sur plusieurs dashboards (meme
    auteur, meme horodatage) et ne doit compter qu'une fois. #4746 : l'index
    permet de ne regarder que les `[REPAIRED]` POSTERIEURS a chaque poste.
    """
    declarations = []
    seen = set()
    for index, entry in enumerate(ordered):
        if not is_degraded(entry):
            continue
        marker = (entry["lane"], entry["ts"])
        if marker in seen:
            continue
        seen.add(marker)
        declarations.append((index, entry))
    return declarations


# #4779 (review ai-01 16/11) : un bloc de code fenced (``` ou ~~~, style
# Markdown) est un EXEMPLE, pas de la prose. On le retire avant le scan des
# marqueurs, sinon un `scope:` cite dans un exemple se lit comme une portee
# et re-scope silencieusement le post. Un bloc non ferme court jusqu'a la fin
# (comportement CommonMark).
FENCED_CODE_RE = re.compile(
    r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n"
    r"(?:.*?^[ \t]{0,3}(?P=fence)[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL)


def strip_fenced_code_blocks(body):
    """Corps sans ses blocs de code fenced (#4779)."""
    return FENCED_CODE_RE.sub("", body or "")


def scope_marker_text(body):
    """Valeur des lignes dediees, sinon portee immediate reconnue (#5874).

    Les lignes dediees restent prioritaires. La prose et les blocs fenced ne
    peuvent pas scoper ; une portee immediate sans cible reconnue est ignoree.
    """
    clean = strip_fenced_code_blocks(body)
    dedicated = "\n".join(match.group("value")
                          for match in SCOPE_MARKER_RE.finditer(clean))
    if dedicated:
        return dedicated
    immediate = re.compile(
        r"\[REPAIRED\](?![A-Za-z0-9_-])[ \t.,;:!?*_—–-]*"
        r"(?:scope|port(?:ée|ee))[ \t*_]*:[ \t*_]*(?P<value>[^\n]+)",
        re.IGNORECASE)
    for match in immediate.finditer(clean):
        value = match.group("value").strip()
        # A free-text word containing digits or an ISO timestamp is not an
        # identifier. Accept an identifier only as the entire value; dedicated
        # scope lines retain their existing, more permissive behavior.
        identifier = value.strip("*_` \t")
        id_form = (re.fullmatch(r"[A-Za-z0-9_:.-]{8,}", identifier)
                   and re.search(r"[A-Za-z]", identifier)
                   and re.search(r"[0-9]", identifier)
                   and re.search(r"[-_]", identifier)
                   and not any(pattern.search(identifier)
                               for pattern in SCOPE_BAD_TARGET_RES)
                   and not SCOPE_WITH_SECONDS_RE.search(identifier))
        if ISSUE_REF_RE.search(value) or SCOPE_TIME_RE.search(value) or id_form:
            return value
    return ""


def repair_scope(repair):
    """(refs, heures, scoped) — ce que ce `[REPAIRED]` NOMME (#4746).

    Les lignes de marqueur dediees sont prioritaires ; sinon une portee
    reconnue immediatement apres le jeton est lue (#5874), avec toute la fin
    de cette ligne : une issue citee derriere la premiere est nommee aussi.
    `scoped` faux = declaration de LANE (ferme tout ce qui precede). Ailleurs
    dans le corps, la prose ne peut PAS scoper.
    """
    marker_text = scope_marker_text(repair["body"])
    if not marker_text:
        return set(), set(), False
    refs = set(ISSUE_REF_RE.findall(marker_text))
    times = {(m.group(1), m.group(2))
             for m in SCOPE_TIME_RE.finditer(marker_text)}
    return refs, times, True


def repair_names(repair, refs, times, escalation):
    """Vrai si la portee du `[REPAIRED]` nomme CETTE escalade (#4746) :
    messageId, reference d'issue de son corps, ou heure de pose `HH:MMZ`.

    Les trois ne se lisent QUE dans la valeur du marqueur `scope:` /
    `portée:` du `[REPAIRED]` — un id ou une heure cites en prose ne nomment
    rien (review ai-01 15/11). Un id trop court n'est pas un marqueur : le
    reconnaitre par sous-chaine ferait matcher du texte ordinaire.
    """
    marker_text = scope_marker_text(repair["body"])
    identifier = escalation.get("id")
    if (isinstance(identifier, str)
            and len(identifier) >= SCOPED_ID_MIN_CHARS
            and re.search(r"(?<![A-Za-z0-9_-])" + re.escape(identifier)
                          + r"(?![A-Za-z0-9_-])", marker_text)):
        return True
    if refs.intersection(ISSUE_REF_RE.findall(escalation["body"])):
        return True
    return (escalation["ts"].strftime("%H"),
            escalation["ts"].strftime("%M")) in times


def repair_closes(repair, escalation):
    """Vrai si ce `[REPAIRED]` ferme cette escalade (#4746).

    Sans marqueur de portee : oui (declaration de lane). Avec : seulement si
    le marqueur la nomme. Une portee qui ne correspond a rien ne ferme donc
    RIEN — l'escalade reste due au cycle suivant. C'est le sens sur : « tout
    fermer » par defaut est exactement le defaut #4746.
    """
    refs, times, scoped = repair_scope(repair)
    return not scoped or repair_names(repair, refs, times, escalation)


def declaration_window_exits(ordered, window_hours):
    """#5002 : (sortie de fenetre, archive) par declaration, ou None.

    Une declaration dont TOUTES les copies lues vivent dans des archives datees
    sort de la lecture quand la plus jeune de ces archives atteint
    `window_hours` — l'organe est sans etat, il ne la lira plus ensuite. Une
    copie vivante, ou une archive sans horodatage (lue a chaque passe,
    `select_recent_archives`), n'expire pas a date connue : None.
    """
    if not window_hours:
        return {}
    newest = {}
    for entry in ordered:
        if not is_degraded(entry):
            continue
        marker = (entry["lane"], entry["ts"])
        stamp = entry.get("archive_at")
        current = newest.get(marker)
        if stamp is None or current is False:
            newest[marker] = False
        elif not isinstance(current, tuple) or stamp > current[0]:
            newest[marker] = (stamp, entry.get("archive"))
    exits = {}
    for marker, newest_copy in newest.items():
        if isinstance(newest_copy, tuple):
            exits[marker] = (newest_copy[0] + timedelta(hours=window_hours),
                             newest_copy[1])
    return exits


def window_exit_notices(escalations, now, horizon_hours, repairable_only=False):
    """Lignes d'avis #5002 : une escalade OUVERTE qui sort de la fenetre.

    « disparait sans avertissement » etait le defaut : rien, dans la sortie de
    l'organe, ne distinguait une escalade lue dans une archive qui expire de
    celle qui reste lisible. L'avis est emis pendant les derniers
    `horizon_hours` (un delai de sonnerie) : la lane qui lance l'organe voit
    laquelle re-poster ou reparer AVANT que l'organe ne la perde. Il ne change
    ni le verdict ni le code de sortie — une escalade qui sort reste due, elle
    cesse seulement d'etre MESUREE.

    `repairable_only` (#5041) : la sonnerie ne nomme aucune escalade rangee a
    part ; l'avis d'une escalade sur defaut connu de l'hote ou sur panne du
    lecteur reste sur la sortie de l'organe, qui porte la liste complete.
    """
    horizon = timedelta(hours=horizon_hours) if horizon_hours else timedelta(0)
    notices = []
    for item in escalations:
        if item["status"] == "repaired" or not item.get("window_exit"):
            continue
        if (repairable_only
                and (item.get("known_defect") or item.get("reader_defect"))):
            continue
        exit_at = parse_ts(item["window_exit"])
        if exit_at > now + horizon:
            continue
        remaining = (exit_at - now).total_seconds() / 3600.0
        notices.append(
            f"{item['lane']} postee {item['posted']} ({item['status']}) : "
            f"derniere copie lisible = archive {item.get('archive')} — "
            f"sort de la fenetre de lecture a {item['window_exit']} "
            f"(dans {remaining:.1f} h) ; sans [REPAIRED] ni re-post, l'organe "
            f"ne la lira plus ni ne la sonnera plus (#5002)")
    return notices


def collect_escalations(entries, now, cycles=DEFAULT_CYCLES,
                        cycle_hours=DEFAULT_CYCLE_HOURS, excerpt_chars=160,
                        archive_window_hours=DEFAULT_ARCHIVE_WINDOW_HOURS):
    """Liste les escalades et leur etat a `now`.

    Resolution : la PREMIERE entree de la meme lane, posterieure a l'escalade,
    portant `[REPAIRED]` et QUI LA FERME. Sans portee, un `[REPAIRED]` est une
    declaration de LANE et ferme toutes ses escalades anterieures — exiger un
    identifiant rendrait le mecanisme inutilisable pour l'agent qui poste sous
    pression. Depuis #4746, un `[REPAIRED]` peut NOMMER son escalade sur une
    ligne de marqueur dediee (`scope: <messageId | #NNNN | HH:MMZ>`, ou
    `portée:`) : il ne ferme alors QUE celle-la — la prose ne scope jamais
    (review ai-01 15/11).

    #4643 : un message crossPoste existe sous plusieurs dashboards avec le
    MEME auteur et le MEME horodatage — chaque copie ouvrait une escalade, la
    sonnerie comptait N fois la meme echeance. Les declarations se
    dedoublonnent sur (lane, poste) ; deux declarations d'une meme lane a deux
    instants differents restent deux escalades distinctes.

    #4730 : chaque item porte `known_defect` (ref du defaut connu de l'hote,
    sinon None). Le STATUT ne change pas -- un tel defaut reste ouvert et du,
    et seul un `[REPAIRED]` de la lane le ferme.

    #4746 : chaque item ferme porte `repaired_by` ({lane, posted, scoped}) —
    `repair_notices` s'en sert pour dire a la lane ce qu'un `[REPAIRED]` SANS
    portee vient de fermer.

    #5002 : chaque item porte `window_exit` (ISO) et `archive` — l'instant ou
    sa derniere copie lisible sort de la fenetre des archives, tant qu'elle
    n'a pas de copie vivante. Null : pas de sortie a date connue.
    """
    ordered = sorted(entries, key=lambda e: e["ts"])
    declarations = degraded_declarations(ordered)
    window_exits = declaration_window_exits(ordered, archive_window_hours)
    window = timedelta(hours=cycles * cycle_hours)
    found = []
    for index, entry in declarations:
        repaired_at = None
        repaired_by = None
        repaired_scoped = False
        # #4857 : reparations vues sous une forme de workspace NON
        # rapprochable (slugifiee) pour la meme machine — declarees a la
        # lane au lieu de rester invisibles.
        unreconciled = []
        entry_identity = lane_identity(entry["lane"])
        for later_index in range(index + 1, len(ordered)):
            later = ordered[later_index]
            later_repaired = is_repaired(later)
            if (later_repaired and lane_identity(later["lane"]) != entry_identity
                    and lane_machine(later["lane"]) == lane_machine(entry["lane"])
                    and workspace_form_slugged(later["lane"])):
                unreconciled.append(later["lane"])
            # #4857 : comparaison par IDENTITE normalisee, jamais brute —
            # `machine|roo-extensions` et `machine|d:/dev/roo-extensions`
            # sont la meme lane ; deux workspaces distincts (CoursIA /
            # roo-extensions) restent etrangers l'un a l'autre.
            if lane_identity(later["lane"]) != entry_identity or not later_repaired:
                continue
            refs, times, scoped = repair_scope(later)
            if scoped and not repair_names(later, refs, times, entry):
                continue
            repaired_at = later["ts"]
            repaired_by = later
            repaired_scoped = scoped
            break
        deadline = entry["ts"] + window
        if repaired_at is not None:
            status = "repaired"
        elif now > deadline:
            status = "overdue"
        else:
            status = "waiting"
        body = DEGRADED_RE.sub(" ", entry["body"], count=1).strip().replace("\n", " ")
        prose = " ".join(body.split())
        exit_info = window_exits.get((entry["lane"], entry["ts"]))
        found.append({
            "lane": entry["lane"],
            "posted": entry["ts"].isoformat().replace("+00:00", "Z"),
            "deadline": deadline.isoformat().replace("+00:00", "Z"),
            "status": status,
            "repaired_at": (repaired_at.isoformat().replace("+00:00", "Z")
                            if repaired_at else None),
            "repaired_by": ({"lane": repaired_by["lane"],
                             "posted": repaired_by["ts"].isoformat().replace(
                                 "+00:00", "Z"),
                             "scoped": repaired_scoped}
                            if repaired_by is not None else None),
            "excerpt": prose[:excerpt_chars],
            # #4730 : sur le corps ENTIER, jamais sur l'extrait tronque.
            "known_defect": classify_known_host_defect(prose),
            # #4729 : idem, corps entier -- la panne du lecteur se cite
            # parfois apres le 160e caractere.
            "reader_defect": classify_reader_defect(prose),
            # #4857 : formes slugifiees NON rapprochees vues pour cette
            # machine — la lane sait POURQUOI sa fermeture ne prend pas.
            "unreconciled_repairs": sorted(set(unreconciled)) or None,
            # #5002 : sortie de la fenetre de lecture, quand elle est datable.
            "window_exit": (exit_info[0].isoformat().replace("+00:00", "Z")
                            if exit_info else None),
            "archive": exit_info[1] if exit_info else None,
        })
    return found


def repair_notices(escalations):
    """#4746 : lignes « REPAIRED <lane> <ts> a ferme N escalade(s) ».

    Un `[REPAIRED]` SANS portee garde le comportement d'origine — il ferme
    toutes les escalades anterieures de sa lane. Quand il en ferme PLUS
    D'UNE, l'organe le dit : la lane voit ce qu'elle vient de fermer, et une
    escalade sans rapport ne peut plus disparaitre en silence. Une fermeture
    unique n'est pas signalee (bruit).
    """
    groups = {}
    for item in escalations:
        by = item.get("repaired_by")
        if not by or by.get("scoped"):
            continue
        groups.setdefault((by["lane"], by["posted"]), []).append(item["posted"])
    notices = []
    for (lane, posted), closed in sorted(groups.items()):
        if len(closed) < 2:
            continue
        notices.append(
            f"REPAIRED {lane} {posted} a fermé {len(closed)} escalade(s) : "
            + ", ".join(sorted(closed)))
    return notices


def readable_lane_escalations(ordered, declarations, identity):
    """(pose, closee) des escalades LUES de la lane — pour le WARN #4990.

    L'ensemble lu est BORNE (fenetre du vif + archives recentes + archives
    plus anciennes du workspace de la lane) : une portee qui nomme une
    escalade sortie de cet ensemble ne trouve RIEN, et la lane ne peut pas
    deviner si sa portee etait vide ou si la cible a disparu de la fenetre.
    On nomme donc les cibles disponibles, avec leur etat de fermeture — le
    WARN devient actionnable au lieu d'etre un cul-de-sac. Mesure po-2028
    28/11 : 130 lignes « portee sans cible » par passe (comptees sur le log
    entier, deux passes), et la question que
    la lane posait (« laquelle poster ? ») n'y repondait pas.
    """
    found = []
    for index, decl in declarations:
        if lane_identity(decl["lane"]) != identity:
            continue
        closed = False
        for later in ordered[index + 1:]:
            if (lane_identity(later["lane"]) != identity
                    or not is_repaired(later)):
                continue
            refs, times, scoped = repair_scope(later)
            if scoped and not repair_names(later, refs, times, decl):
                continue
            closed = True
            break
        found.append((decl["ts"].isoformat().replace("+00:00", "Z"), closed))
    return found


def orphan_scope_notices(entries):
    """#4990 : lignes « portee sans cible » — un `[REPAIRED]` PORTE un
    marqueur de portee qui ne nomme aucune escalade anterieure lue de sa lane.

    Le comportement ne change pas : une portee qui ne nomme rien ne ferme
    RIEN (#4746). L'organe le DIT au passage suivant, au lieu que la lane le
    decouvre a la sonnerie. Cas mesure po-2028 26-28/11 : `scope: 15:24Z`
    (heure de l'evenement) pour une escalade POSEE a 15:26Z — deux jours de
    SONNERIE apres la reparation, sans un mot de l'organe.

    La ligne nomme aussi les escalades LUES de la lane (`readable_lane_escalations`)
    et dit que la cible peut avoir sorti de la fenetre de lecture : un WARN
    ne prouve donc pas que la portee est mal ecrite, il prouve qu'elle ne
    nomme plus rien de lisible.

    #5016 (c) : la ligne nomme LE cas qui s'applique (`scope_case`) — portee
    vide, texte libre sans cible, cible mal formee ou cible hors fenetre —
    au lieu de citer plusieurs a la fois ; la lane sait ce qu'elle doit
    corriger.
    """
    ordered = sorted(entries, key=lambda e: e["ts"])
    declarations = degraded_declarations(ordered)
    notices = []
    seen = set()
    for index, entry in enumerate(ordered):
        if not is_repaired(entry):
            continue
        refs, times, scoped = repair_scope(entry)
        # #4643 : un [REPAIRED] crossPoste n'est signale qu'une fois.
        if (entry["lane"], entry["ts"]) in seen:
            continue
        if not scoped:
            blank = re.search(r"^[ \t]{0,3}(?:scope|port(?:ée|ee))[ \t]*:[ \t]*\r?$",
                              strip_fenced_code_blocks(entry["body"]),
                              re.IGNORECASE | re.MULTILINE)
            if blank:
                seen.add((entry["lane"], entry["ts"]))
                posted = entry["ts"].isoformat().replace("+00:00", "Z")
                notices.append(
                    f"WARN portee sans cible : [REPAIRED] {entry['lane']} {posted} "
                    "scope= — aucune portee lue, fermeture de lane. "
                    "Cas : portee vide ; preciser une cible sur la meme ligne")
            continue
        seen.add((entry["lane"], entry["ts"]))
        identity = lane_identity(entry["lane"])
        if any(decl_index < index and lane_identity(decl["lane"]) == identity
               and repair_names(entry, refs, times, decl)
               for decl_index, decl in declarations):
            continue
        value = " ".join(scope_marker_text(entry["body"]).split())
        posted = entry["ts"].isoformat().replace("+00:00", "Z")
        targets = readable_lane_escalations(ordered, declarations, identity)
        # Chaque cible porte la forme que l'organe LIT : la lane recopiait
        # l'instant ISO liste ici, et cette forme n'est pas lue (cas
        # po-2025:claudish 03/12, portee `15:24:54Z` pour une escalade posee
        # a 15:24:54.762Z).
        listed = ", ".join(
            f"{pose} ({'closee' if closed else 'ouverte'}, "
            f"scope: {scope_form(pose)})"
            for pose, closed in reversed(targets[-5:]))
        if len(targets) > 5:
            listed += f" (+{len(targets) - 5} autre(s))"
        seconds = SCOPE_WITH_SECONDS_RE.search(value)
        if seconds:
            listed += (f" — portee ecrite avec des secondes "
                       f"({seconds.group(0)}) : NON lue, la forme attendue "
                       f"est HH:MMZ")
        notices.append(
            f"WARN portee sans cible : [REPAIRED] {entry['lane']} {posted} "
            f"scope={value} — aucune escalade lue de la lane ne correspond, "
            f"rien n'est ferme (HH:MMZ = heure de POSE de l'escalade ; "
            f"forme la plus sure : son messageId). "
            f"Cas : {scope_case(value)} ; "
            f"escalades lues de la lane : {listed or 'aucune'}")
    return notices


def scope_inline_occurrences(body):
    """(#5756) Occurrences du marqueur `scope:` / `portée:` ecrites HORS de
    leur ligne — une par occurrence : (le mot et sa valeur, la FORME).

    Depuis #5874, une portee immediate avec cible reconnue peut etre lue ;
    cette fonction classe toujours les occurrences hors ligne. L'appelant
    distingue les portees lues des autres avec `repair_scope`. Seul le marqueur
    SUIVI D'UNE VALEUR est compte.

    La FORME est distinguee (review rx#5816, 25/12) :

    * `token` — l'occurrence est sur la LIGNE DU JETON (`[REPAIRED] scope: …`) :
      la forme mesuree du 24/12 — la lane a voulu ecrire sa portee et l'a
      ecrite derriere le jeton ; c'est la seule forme qui donne une ligne
      d'avertissement (une escalade fermee par erreur se repose) ;
    * `decorated` — la portee est SEULE sur sa ligne, derriere une decoration
      que la lecture refuse (indentation de 4 espaces et plus, puce, chevron,
      code en ligne, emphase) : une portee VOLUE que la lecture ignore ;
    * `body` — l'occurrence est dans une phrase : souvent une CITATION (une
      lane qui explique ce qu'une autre portee faisait).

    Les trois sont comptees, une seule donne une ligne.
    """
    found = []
    for line in strip_fenced_code_blocks(body).splitlines():
        if SCOPE_MARKER_RE.match(line):
            # Ligne de marqueur : elle EST lue ; un second `scope:` dans sa
            # valeur fait partie de la valeur.
            continue
        on_token_line = bool(REPAIRED_RE.search(line))
        if not on_token_line:
            decorated = SCOPE_DECORATED_LINE_RE.match(line)
            if decorated:
                found.append((decorated.group(0).strip(), "decorated"))
                continue
        for match in SCOPE_INLINE_RE.finditer(line):
            found.append((match.group(0).strip(),
                          "token" if on_token_line else "body"))
    return found


def inline_scope_entries(entries):
    """(#5756) [(lane, ts, occurrences, scoped)] des `[REPAIRED]` dont le
    corps porte une ecriture de portee hors de sa ligne de marqueur.

    `scoped` dit si le corps porte une portee LUE (`repair_scope`), sur
    ligne dediee ou immediatement apres le jeton (#5874) : ce cas ne ferme
    pas toute la lane et est compte a part, sans avertissement contraire.

    Un `[REPAIRED]` crossPoste n'est compte qu'une fois (#4643).
    """
    ordered = sorted(entries, key=lambda e: e["ts"])
    found = []
    seen = set()
    for entry in ordered:
        if not is_repaired(entry):
            continue
        key = (entry["lane"], entry["ts"])
        if key in seen:
            continue
        seen.add(key)
        occurrences = scope_inline_occurrences(entry["body"])
        if occurrences:
            found.append((entry["lane"], entry["ts"], occurrences,
                          repair_scope(entry)[2]))
    return found


def inline_scope_repairs(entries):
    """#5756 : [(lane, ts, occurrences)] des `[REPAIRED]` SANS ligne de portee
    lue, dont le corps porte `scope:` ou `portée:` HORS d'une ligne de
    marqueur, dans l'ordre du temps.

    Ces cas seuls ferment TOUTE la lane (la portee ecrite hors ligne est
    ignoree) : ce sont eux qui portent la ligne d'avertissement. Un
    `[REPAIRED]` qui porte une portee lue est compte a part
    (`inline_scope_with_marker`) — l'avertir « ferme toute la lane » serait
    faux. Depuis #5874, cela inclut certaines portees immediates.
    """
    return [(lane, ts, occurrences)
            for lane, ts, occurrences, scoped in inline_scope_entries(entries)
            if not scoped]


def inline_scope_with_marker(entries):
    """(#5756, review rx#5816) : les memes ecritures, mais sur un `[REPAIRED]`
    qui porte EN OUTRE une ligne de portee LUE — comptees a part, sans ligne
    d'avertissement : ce `[REPAIRED]` ne ferme que ce que sa portee nomme.
    """
    return [(lane, ts, occurrences)
            for lane, ts, occurrences, scoped in inline_scope_entries(entries)
            if scoped]


def inline_notice(lane, moment, occurrence):
    """(#5756) La ligne « portee ecrite hors de sa ligne » — une par ecriture
    sur la ligne du jeton."""
    posted = moment.isoformat().replace("+00:00", "Z")
    return (
        f"WARN portee ecrite hors de sa ligne : NON LUE, fermeture de "
        f"lane — [REPAIRED] {lane} {posted} : « {occurrence} » — ecrite sur "
        f"la ligne du jeton ; ecrire la portee sur SA LIGNE "
        f"(`scope: <messageId | #NNNN | HH:MMZ>`, une seule, "
        f"indentation <= 3 espaces) ; telle quelle, elle est lue comme "
        f"de la prose et ce [REPAIRED] ferme toute la lane")


def inline_notices_for(repairs):
    """(inline_repairs) -> les lignes « portee ecrite hors de sa ligne ».

    Seule la forme `token` donne une ligne (review rx#5816, 25/12) : une
    escalade fermee par erreur se repose. Les formes `decorated` et `body`
    sont COMPTEES (dans le rapport et le JSON) sans ligne — une citation dans
    la prose ne se corrige pas comme une portee derriere le jeton, et une
    ligne par ecriture ferait des centaines de lignes par passe.
    """
    return [inline_notice(lane, moment, occurrence)
            for lane, moment, occurrences in repairs
            for occurrence, form in occurrences if form == "token"]


def inline_scope_notices(entries):
    """#5756 : lignes « portee ecrite hors de sa ligne ».

    Une portee ecrite hors de sa ligne n'est pas lue : le `[REPAIRED]`
    redevient une declaration de lane et ferme TOUTE la lane. L'organe le
    DIT, comme il dit le cas inverse (#4990). Un `[REPAIRED]` qui porte
    EN OUTRE une ligne de portee lue ne ferme pas toute la lane : il n'est
    PAS signale ici (il est compte a part).
    """
    return inline_notices_for(inline_scope_repairs(entries))


def unmeasured_closures(entries, escalations):
    """#5178 (a) : [(lane, ts, fermees)] des `[REPAIRED]` qui ont ferme au
    moins une escalade sans citer de valeur mesuree APRES le geste — TOUTES
    les fermetures lues, de n'importe quel age.

    La mesure attendue est une ligne `mesure a <heure UTC> : <valeur>`
    (`MESURE_RE` ; l'heure seule `HH:MMZ` et l'instant ISO complet se lisent
    l'un et l'autre). Avertissement seul : la fermeture reste acceptee, rien
    n'est rouvert, le code de sortie ne bouge pas.

    Cette liste est le COMPTEUR. Les LIGNES n'en portent que les fermetures
    POSTEES depuis l'annonce de la forme (`measurement_notices_for`,
    `MEASURE_FORM_ANNOUNCED`) : une fermeture ecrite avant l'annonce ne
    mesure pas l'adoption de la forme, et personne ne peut plus la corriger
    (review rx#5816, 25/12 : 865 lignes par passe complete).
    """
    bodies = {(entry["lane"], entry["ts"]): entry["body"]
              for entry in entries if is_repaired(entry)}
    closed = {}
    for item in escalations:
        by = item.get("repaired_by")
        if not by:
            continue
        key = (by["lane"], parse_ts(by["posted"]))
        closed[key] = closed.get(key, 0) + 1
    found = []
    for (lane, moment), count in sorted(closed.items(),
                                        key=lambda pair: (pair[0][1], pair[0][0])):
        body = bodies.get((lane, moment))
        # Un `[REPAIRED]` dont le CORPS n'est pas lu (fenetre, archive sortie)
        # ne dit rien : le compter comme « sans mesure » serait une mesure
        # d'absence de lecture, pas une absence de mesure. Le compteur et les
        # lignes portaient donc le meme nombre.
        if body is None:
            continue
        if not MESURE_RE.search(body):
            found.append((lane, moment, count))
    return found


def measurement_notice(lane, moment, count):
    """(#5178 (a)) La ligne « fermeture sans mesure » — la forme EXACTE et un
    exemple (review rx#5816, 25/12 : une lane qui obeit mot pour mot a
    l'avertissement doit etre lue au passage suivant)."""
    return (
        f"WARN fermeture sans mesure : [REPAIRED] {lane} "
        f"{moment.isoformat().replace('+00:00', 'Z')} a ferme {count} "
        f"escalade(s) sans citer de valeur mesuree apres le geste — forme "
        f"attendue, une ligne : « mesure a <heure UTC> : <valeur> » "
        f"(exemple : « mesure a 18:05Z : 42/42 sondes OK » ; l'heure seule "
        f"en HH:MMZ ou l'instant ISO complet se lisent aussi, « mesure », "
        f"« mesuré » ou « mesurée », « a » ou « à ») ; la fermeture reste "
        f"acceptee, rien n'est rouvert")


def measurement_notices_for(unmeasured, since=None):
    """(unmeasured_closures) -> les lignes « fermeture sans mesure ».

    `since` (instant de POSE) : seules les fermetures postees depuis cet
    instant portent une ligne — la forme n'existait pas avant son annonce,
    les avertir ne mesure aucune adoption et noie le rapport. `None` : toutes
    les lignes (usage interne).
    """
    return [measurement_notice(lane, moment, count)
            for lane, moment, count in unmeasured
            if since is None or moment >= since]


def measurement_notices(entries, escalations, since=MEASURE_FORM_ANNOUNCED):
    """#5178 (a) : lignes « fermeture sans mesure » — la lane, l'heure et le
    nombre d'escalades fermees, pour les seules fermetures POSTEES depuis
    l'annonce de la forme."""
    return measurement_notices_for(
        unmeasured_closures(entries, escalations), since=since)


def scope_case(value):
    """#5016 (c) : LE cas qui s'applique a une portee sans cible — UN seul.

    `portee vide` : la valeur est vide. `texte libre sans cible` : la valeur
    ne nomme AUCUNE cible et ne ressemble a rien — du texte libre (46 des 66
    formes du tableau de #5016, 05/12 — chiffres de l'issue, non remesures),
    pas une portee vide. `cible mal formee` :
    elle contient une forme qui ressemble a une cible sans en etre une
    (heure hors bornes, `HH:MM` sans son `Z`, instant ISO complet, `#N` d'un
    seul chiffre). `cible hors fenetre` : elle nomme une cible bien formee,
    qu'aucune escalade lue de la lane ne porte — la cible a pu sortir de la
    fenetre de lecture.

    UN seul cas par valeur (review rx#5816, 25/12) : une valeur mal formee
    reste « mal formee » — elle ne parle pas aussi de fenetre.
    """
    value = (value or "").strip()
    if not value:
        return "portee vide"
    if (any(pattern.search(value) for pattern in SCOPE_BAD_TARGET_RES)
            or SCOPE_WITH_SECONDS_RE.search(value)
            or SCOPE_BAD_REF_RE.search(value)):
        return "cible mal formee"
    named = bool(ISSUE_REF_RE.search(value) or SCOPE_TIME_RE.search(value)
                 or any(re.search(r"[A-Za-z]", token) and re.search(r"[0-9]", token)
                        for token in SCOPE_ID_LIKE_RE.findall(value)))
    if named:
        return "cible hors fenetre"
    return "texte libre sans cible"


def lane_filter_identity(text):
    """Identite d'une lane demandee au filtre `--lane` (#5232).

    Accepte `machine:workspace` et `machine|workspace` et rend la MEME forme
    que `lane_identity` (`machine|feuille`, insensible a la casse) : la
    comparaison d'une lane demandee avec les lanes lues passe par UNE seule
    reduction.

    Un nom d'espace ecrit comme un chemin se demande par son DERNIER DOSSIER
    (decision ai-01 27/12, #5232) : `machine:33348-review-20261222` designe
    `machine|D:/Dev/CoursIA-2/.tmp/33348-review-20261222` — meme reduction
    `lane_workspace_leaf` ; le chemin entier reste accepte.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    if "|" in raw:
        machine, workspace = raw.split("|", 1)
    elif ":" in raw:
        machine, workspace = raw.split(":", 1)
    else:
        return raw.lower()
    leaf = lane_workspace_leaf(workspace).lower()
    machine = machine.strip().lower()
    return f"{machine}|{leaf}" if leaf else machine


def lane_summary(entries, escalations):
    """Resume par lane (#5232) : compte par statut, par lane LUE.

    Toutes les lanes lues y figurent, y compris celles qui n'ont aucune
    escalade : une lane propre doit avoir sa ligne, sinon la machine qui
    filtre ne voit pas ce qui la concerne. La cle est l'IDENTITE de lane
    (`machine|feuille`), comme partout ailleurs — deux formes du meme
    workspace ne font pas deux lignes.
    """
    summary = {}
    for entry in entries:
        summary.setdefault(lane_identity(entry["lane"]),
                           {"overdue": 0, "waiting": 0, "repaired": 0})
    for item in escalations:
        row = summary.setdefault(lane_identity(item["lane"]),
                                 {"overdue": 0, "waiting": 0, "repaired": 0})
        row[item["status"]] += 1
    return {lane: summary[lane] for lane in sorted(summary)}


def load_entries(paths):
    """(entries, errors). Un fichier illisible ne masque pas les autres."""
    entries = []
    errors = []
    for path in paths:
        try:
            entries.extend(parse_entries(Path(path).read_text(encoding="utf-8", errors="replace")))
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    return entries, errors


def default_dashboard_files(dashboard_dir):
    """Tous les dashboards de premier niveau.

    Les copies de conflit DriveFS (`workspace-x (1).md`) sont exclues : elles
    dupliquent des escalades deja lues et feraient compter deux fois la meme
    echeance (#4439, meme famille que le piege des jumeaux).
    """
    root = Path(dashboard_dir)
    return sorted(p for p in root.glob("*.md")
                  if " (" not in p.name and p.name != "mcp-dashboard.md")


# Chargeur du store, injectable pour les tests (aucun reseau en CI) :
# un test qui substitue cette globale voit le repli miroir sans lever un client.
_store_loader = None


def type_from_key(key):
    """global | machine | workspace — la cle du dashboard porte son type."""
    if key == "global":
        return "global"
    if key.startswith("machine-"):
        return "machine"
    return "workspace"


def read_arguments_for_key(key, intercom_limit):
    """Arguments `read` pour la cle — AVEC l'identifiant (review Hermes 04/11,
    trouve en implementant les reserves) : un `read` type=workspace sans
    `workspace` renvoie le dashboard DU SIEGE, pas celui de la cle — N
    dashboards workspace auraient lu N fois le meme, dupliquant chaque
    escalade. La cle porte l'id : `workspace-<id>` / `machine-<id>`.

    `format: json` (review ai-01 04/11, MUST) : le markdown derive par
    `buildMarkdownOutput` ne porte pas les tags, donc une declaration faite
    par l'API canonique disparaissait. Le JSON porte `tags` — on demande la
    source, pas son rendu.
    """
    arguments = {"action": "read", "section": "intercom",
                 "intercomLimit": intercom_limit, "format": "json"}
    if key == "global":
        arguments["type"] = "global"
    elif key.startswith("machine-"):
        arguments["type"] = "machine"
        # #4517 (reouverte 11/11) : le parametre de l'outil est `machineId`.
        # `machine` est ignore -- le serveur lisait alors SON dashboard
        # machine pour chaque cle machine-* (sonde 11/11 : machine=po-2024
        # -> machine-myia-ai-01), et une escalade postee sur un autre
        # dashboard machine restait invisible.
        arguments["machineId"] = key[len("machine-"):]
    elif key.startswith("workspace-"):
        arguments["type"] = "workspace"
        arguments["workspace"] = key[len("workspace-"):]
    else:
        # Cle sans prefix connu : traitee comme workspace nu, id = cle entiere.
        arguments["type"] = "workspace"
        arguments["workspace"] = key
    return arguments


def read_archive_arguments_for_key(key, archive_file=None):
    """Arguments `read_archive` pour la cle (#4643). L'identification est
    CELLE du `read` vivant, par construction : la correction #4647 (`machineId`,
    pas `machine`) doit valoir pour les DEUX lecteurs — dupliquer le dispatch
    d'identite referait un jour la faute corrigee. On part donc des arguments
    du read et on ne change que l'action (et le fichier demande).

    Sans fichier, l'appel liste les archives : `maxChars: 0` demande TOUS les
    noms (#5342 : la liste est bornee par defaut, les plus recents d'abord).
    """
    arguments = read_arguments_for_key(key, 0)
    arguments.pop("intercomLimit", None)
    arguments.pop("format", None)
    arguments.pop("section", None)
    arguments["action"] = "read_archive"
    if archive_file is not None:
        arguments["archiveFile"] = archive_file
    else:
        arguments["maxChars"] = 0
    return arguments


def archive_name_stamp(name):
    """Horodatage porte par le NOM d'une archive, ou None s'il est illisible.

    Le nom est la seule datation disponible sans lire le fichier : c'est lui
    qui borne la fenetre (#4643). Un nom sans horodatage n'est jamais classe
    « vieux » ici — la fenetre le CONSERVE (impossible de prouver qu'il est
    vieux), la seconde passe l'IGNORE (il a deja ete lu par la fenetre).
    """
    match = ARCHIVE_NAME_TS_RE.search(name)
    if match is None:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%dT%H-%M-%S"
                                 ).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def select_recent_archives(names, now, window_hours):
    """Noms d'archives crees dans la fenetre, par l'horodatage du NOM (#4643).

    Un nom sans horodatage parsable est CONSERVE : impossible de prouver qu'il
    est vieux, et une archive non lue est exactement l'angle mort que ce
    lecteur existe pour fermer.
    """
    if not window_hours:
        return list(names)
    cutoff = (now - timedelta(hours=window_hours)) if now is not None else None
    if cutoff is None:
        return list(names)
    kept = []
    for name in names:
        stamp = archive_name_stamp(name)
        if stamp is None or stamp >= cutoff:
            kept.append(name)
    return kept


def lane_workspace_leaf(workspace):
    """Dernier segment d'un workspace, separateurs ``\\`` et ``/`` (#4857).

    C'est LA reduction d'identite : `roo-extensions` et `d:/dev/roo-extensions`
    designent le meme workspace. Extraite pour que `lane_workspace_keys()` et
    `lane_identity()` partagent une seule reduction, pas deux qui derivent.
    """
    return workspace.replace("\\", "/").rstrip("/").split("/")[-1].strip()


@lru_cache(maxsize=4096)
def lane_identity(lane):
    """Identite de lane pour TOUTES les comparaisons de fermeture (#4857).

    Machine insensible a la casse (le store sert `machine-myia-po-2028` ET
    `machine-MYIA-PO-2028`), workspace reduit a son dernier segment et
    insensible a la casse. Rend `machine|feuille` — machine seule si le
    workspace est vide. Le store mesure trois formes pour un meme workspace
    (`roo-extensions`, `d:/dev/roo-extensions`, `d--dev-roo-extensions`) :
    les deux premieres se rapprochent ici, la troisieme est declaree non
    rapprochable par `workspace_form_slugged()`, jamais devinee.
    """
    if "|" not in lane:
        return lane.strip().lower()
    machine, workspace = lane.split("|", 1)
    identity_machine = machine.strip().lower()
    leaf = lane_workspace_leaf(workspace).lower()
    if not leaf:
        return identity_machine
    return f"{identity_machine}|{leaf}"


def lane_machine(lane):
    """Partie machine d'une lane, insensible a la casse (#4857)."""
    return lane.split("|", 1)[0].strip().lower()


def workspace_form_slugged(lane):
    """True si le workspace d'une lane porte la signature de slugification.

    `d--dev-roo-extensions` (chemin slugifie par un serialiseur) n'est PAS
    rapprochable de `roo-extensions` : le `-` y est aussi le separateur des
    noms legitimes (`CoursIA-2`, `roo-extensions` lui-meme). Reduire sur `-`
    fusionnerait des workspaces distincts — l'organe DECLARE la forme au
    lieu de la deviner (#4857, critere 3 : jamais en silence).
    """
    if "|" not in lane:
        return False
    return "--" in lane_workspace_leaf(lane.split("|", 1)[1])


# #5232 : un nom d'espace conforme tient sur un segment. Trois signatures de
# chemin, et rien d'autre — la forme slugifiee (`d--dev-…`, #4857) n'en est
# pas une : elle est declaree par `workspace_form_slugged()`, jamais devinee
# ici.
PATH_SEPARATOR_RE = re.compile(r"[/\\]")
DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")


def lane_workspace_is_path(lane):
    """Vrai si le nom d'espace d'une lane est un CHEMIN (#5232).

    `myia-po-2026|D:/Dev/CoursIA-2/.tmp/33348-review-20261222` : le poste de
    travail n'a pas resolu son espace de travail et a signe du repertoire
    courant de son worktree. Un nom d'espace (`roo-extensions`, `CoursIA-2`,
    `d--dev-CoursIA`) ne porte ni separateur de chemin ni lettre de lecteur.
    """
    if "|" not in lane:
        return False
    workspace = lane.split("|", 1)[1].strip()
    if not workspace:
        return False
    return bool(PATH_SEPARATOR_RE.search(workspace)
                or DRIVE_LETTER_RE.match(workspace))


def nonconforming_lane_identities(entries):
    """Identites (`machine|feuille`) des lanes NON CONFORMES (#5232).

    Une lane est non conforme quand son nom d'espace est un chemin
    (`lane_workspace_is_path`) et qu'AUCUNE de ses entrees ne porte un nom
    d'espace simple. La regle se lit par IDENTITE, comme le compte des lanes
    (#4857) : `machine|d:/dev/roo-extensions` et `machine|roo-extensions` sont
    une seule lane — celle qui poste sous les deux formes reste une lane
    conforme, atteignable par son nom. La forme du MESSAGE ne fait pas la
    conformite de la lane.
    """
    path = set()
    plain = set()
    for entry in entries:
        identity = lane_identity(entry["lane"])
        if lane_workspace_is_path(entry["lane"]):
            path.add(identity)
        else:
            plain.add(identity)
    return path - plain


def escalation_message_ids(entries):
    """`{(lane, poste) : id du message}` des declarations `[DEGRADED]` lues
    (#5232) — la cle est celle du dedoublonnage #4643, la valeur celle de la
    ligne `[msg: id]` (None quand la lecture ne la porte pas).
    """
    ids = {}
    for _index, entry in degraded_declarations(
            sorted(entries, key=lambda e: e["ts"])):
        ids[(entry["lane"],
             entry["ts"].isoformat().replace("+00:00", "Z"))] = entry.get("id")
    return ids


def nonconforming_item_note(item, message_ids=None):
    """Ligne d'identite d'une escalade de lane non conforme (#5232) : l'id du
    message, l'espace tel qu'il a ete lu, l'alias de selection (`--lane
    machine:<dernier dossier>`)."""
    machine, _sep, workspace = item["lane"].partition("|")
    identifier = (message_ids or {}).get((item["lane"], item["posted"]))
    # Sans ligne `[msg: id]`, la portee #4746 nomme l'escalade par son heure
    # de POSE — la seule forme d'heure qu'elle lise.
    target = (f"[msg: {identifier}]" if identifier
              else f"[msg: aucun] portee : scope: {scope_form(item['posted'])}")
    return (f"{target} espace lu : {workspace.strip()} ; "
            f"selection : --lane {machine.strip().lower()}:"
            f"{lane_workspace_leaf(workspace)}")


def lane_workspace_keys(lane, keys):
    """Cles de dashboard candidates pour le workspace d'une lane (#4643).

    La fermeture non crossPostee vit sur le dashboard du workspace de la lane
    (« il suffit de lire le dashboard ou sa lane poste », ai-01 14/11). Le
    champ workspace d'une lane est tantot un nom court (`roo-extensions`),
    tantot un chemin (`d:/dev/roo-extensions`) : on essaie la forme brute puis
    son dernier segment. On ne rend QUE des cles reellement servies par le
    store : un dashboard absent du listing n'a pas d'archive a relire, et
    l'inventer ferait echouer la passe sur une cle fantome.
    """
    if "|" not in lane:
        return []
    workspace = lane.split("|", 1)[1].strip()
    if not workspace:
        return []
    candidates = [f"workspace-{workspace}"]
    # #4857 : reduction partagee avec lane_identity() — une seule logique.
    leaf = lane_workspace_leaf(workspace)
    if leaf and leaf != workspace:
        candidates.append(f"workspace-{leaf}")
    served = {key.lower(): key for key in keys}
    chosen = []
    for candidate in candidates:
        match = candidate if candidate in keys else served.get(candidate.lower())
        if match is not None and match not in chosen:
            chosen.append(match)
    return chosen


class ArchivePassBudget:
    """Budget de la passe d'archives : temps IMMOBILISE, plus un plafond mural.

    #4951 — la distinction que la passe doit faire n'est pas « combien de temps
    a-t-elle pris » mais « avance-t-elle ». Un siege a proxy distant lit 765
    archives en 873 s sans rien perdre ; un G: gele lit 68 archives mortes en
    680 s de timeouts. Le temps mural ne distingue pas les deux, le temps
    immobile le fait :

      - `charge_stall()` ne recoit QUE les tentatives qui n'ont pas rendu de
        contenu (transport muet) — une lecture saine ne consomme rien ;
      - `ceiling_s` est un dernier recours : une passe qui progresse mais dont
        chaque lecture est lente n'a pas de temps immobile a opposer, elle
        doit quand meme finir.

    Le premier motif atteint est FIGE (`exhausted_reason`) : les archives
    sautees portent la raison reelle de leur saut, et deux appels successifs
    rendent le meme texte.

    0 ou negatif sur l'un des deux plafonds = celui-la est desactive.
    """

    def __init__(self, stall_budget_s=None, ceiling_s=None):
        self.stall_budget_s = (stall_budget_s
                               if stall_budget_s and stall_budget_s > 0
                               else None)
        self.ceiling_s = (ceiling_s
                          if ceiling_s and ceiling_s > 0 else None)
        self.stalled_s = 0.0
        self.started_at = None      # monotonic ; pose au premier appel d'archive
        self.exhausted_reason = None

    def start(self):
        """Pose le chronometre mural au PREMIER appel d'archive de la passe.

        Les lectures vivantes qui precedent ne le consomment pas, et une
        execution sans archives ne construit aucun chronometre (#4661).
        """
        if self.started_at is None:
            self.started_at = time.monotonic()

    def charge_stall(self, elapsed_s):
        """Ajoute le temps d'une tentative MUETTE au temps immobile."""
        if self.started_at is None or not elapsed_s or elapsed_s <= 0:
            return
        self.stalled_s += elapsed_s

    def check(self):
        """None si la passe peut continuer, sinon la raison (texte court)."""
        if self.exhausted_reason is not None:
            return self.exhausted_reason
        if (self.stall_budget_s is not None
                and self.stalled_s > self.stall_budget_s):
            self.exhausted_reason = (
                f"temps immobile {self.stalled_s:.0f} s au-dela du budget "
                f"{self.stall_budget_s:.0f} s")
            return self.exhausted_reason
        if (self.ceiling_s is not None and self.started_at is not None
                and time.monotonic() - self.started_at > self.ceiling_s):
            self.exhausted_reason = (
                f"plafond mural {self.ceiling_s:.0f} s depasse")
            return self.exhausted_reason
        return None


def second_pass_old_closures(entries, keys, archive_cutoff, call, url, bearer,
                             timeout, archive_budget):
    """#4643 (rouverte 14/11) : relit les archives ANTERIEURES a la fenetre.

    Le defaut mesure par ai-01 le 14/11 : une escalade crossPostee survit dans
    le vif et dans les archives recentes des autres dashboards, alors que sa
    fermeture — postee seulement sur le dashboard de sa lane — a ete archivee
    plus tot et sort de la fenetre d'archives. La fenetre s'applique aux DEUX
    cotes, donc la fermeture disparait AVANT l'escalade : l'organe classe
    `overdue` une escalade fermee depuis deux jours, et sonne le user.

    Le declencheur est la coupure d'ARCHIVES (`archive_cutoff`), pas celle des
    echeances : une fermeture postee apres `archive_cutoff` vit dans une
    archive creee apres elle, donc dans la fenetre — seule une escalade
    anterieure a la coupure peut avoir une fermeture hors champ.

    Seconde passe, bornee par le MEME budget que la fenetre (#4661/#4951 :
    temps immobile + plafond mural) : pour
    chaque escalade encore ouverte dont la pose precede `archive_cutoff`, on
    relit les archives du workspace de sa lane, de la plus recente a la plus
    ancienne, jusqu'a sa date de pose. On ne retient que les FERMETURES de ces
    archives : les `[DEGRADED]` qu'elles contiennent sont hors fenetre par
    construction et ne doivent pas ressusciter comme echeances.

    Rend (closures, errors). Un listing illisible ou un budget epuise rend une
    erreur d'instrument : l'appelant sort en 1 et la sonnerie est annulee
    (#4655 W3). Jamais un `overdue` rendu comme verdict sur une mesure
    partielle — `errors` force exit 1, et le code 2 n'est jamais atteint.
    """
    ordered = sorted(entries, key=lambda entry: entry["ts"])
    declarations = degraded_declarations(ordered)
    open_posts = []
    for index, entry in declarations:
        if entry["ts"] >= archive_cutoff:
            # Couverte par la fenetre vivante + archives recentes : rien a
            # ajouter, la premiere passe a fait le travail.
            continue
        if any(lane_identity(later["lane"]) == lane_identity(entry["lane"])
               and is_repaired(later)
               and repair_closes(later, entry)
               for later in ordered[index + 1:]):
            continue
        open_posts.append(entry)
    if not open_posts:
        return [], []

    errors = []
    by_key = {}
    unresolved = set()
    for entry in open_posts:
        candidates = lane_workspace_keys(entry["lane"], keys)
        if not candidates:
            unresolved.add(entry["lane"])
            continue
        by_key.setdefault(candidates[0], []).append(entry)
    for lane in sorted(unresolved):
        print(f"WARNING: {lane}: dashboard workspace absent du store — "
              f"fermeture archivee au-dela de la fenetre non verifiable "
              f"(seconde passe) ; non bloquant", file=sys.stderr)

    live_closures = [entry for entry in ordered if is_repaired(entry)]
    closures = []
    for key, posts in sorted(by_key.items()):
        reason = archive_budget.check()
        if reason is not None:
            errors.append(
                f"{key}: budget d'archives epuise AVANT la seconde passe "
                f"({reason}) — fermetures archivees au-dela de la fenetre non "
                f"relues ; mesure partielle")
            continue
        listing = call(read_archive_arguments_for_key(key), url, bearer,
                       timeout=timeout)
        names, listing_gap_note = archive_listing_after_pg_gap_retry(
            call, key, listing, url=url, bearer=bearer, timeout=timeout,
            budget=archive_budget)
        if names is None:
            errors.append(f"{key}: listing des archives illisible (seconde "
                          f"passe) — une fermeture archivee au-dela de la "
                          f"fenetre serait invisible")
            continue
        if listing_gap_note is not None:
            # #4981 : une liste de noms partielle n'est pas une fenetre —
            # une fermeture archivee dans un lot PG non liste serait
            # invisible, la passe continue sur ce qu'elle voit mais se
            # declare partielle (fail-closed, symetrie de la lecture #5004).
            errors.append(
                f"{key}: listing des archives a fenetre PG partielle "
                f"({listing_gap_note}) (seconde passe) — des lots servis par "
                f"PG ne sont pas listes ; une fermeture archivee au-dela de "
                f"la fenetre serait invisible ; mesure partielle")
        oldest_post = min(entry["ts"] for entry in posts)
        older = []
        for name in names:
            stamp = archive_name_stamp(name)
            if stamp is None:
                continue
            if oldest_post <= stamp < archive_cutoff:
                older.append((stamp, name))
        older.sort()
        remaining = list(posts)
        for _stamp, name in reversed(older):
            if not remaining:
                break
            reason = archive_budget.check()
            if reason is not None:
                errors.append(
                    f"{key}/{name}: budget d'archives epuise pendant la "
                    f"seconde passe ({reason}) — {len(remaining)} "
                    f"fermeture(s) archivee(s) "
                    f"non verifiee(s) ; mesure partielle")
                break
            # #4729 : la relance muette vit dans le `call` recu (read_store
            # de la passe principale) — meme contrat que la fenetre.
            archive_result = call(
                read_archive_arguments_for_key(key, archive_file=name),
                url, bearer, timeout=timeout, return_rejected_text=True)
            rejected = archive_rejected_text(archive_result)
            husk_gap_retry = None
            if (rejected is not None
                    and archive_husk_pg_gap_is_transient(rejected)):
                # #4981 constat 2 : PG muet sur cette lecture — relance UNE
                # fois, budget demande avant (meme contrat que #5004).
                if archive_budget.check() is not None:
                    husk_gap_retry = "non tentee : budget d'archives epuise"
                else:
                    archive_result = call(
                        read_archive_arguments_for_key(key, archive_file=name),
                        url, bearer, timeout=timeout,
                        return_rejected_text=True)
                    rejected = archive_rejected_text(archive_result)
                    husk_gap_retry = ("sans succes" if rejected is not None
                                      else "servie")
            if rejected is not None:
                if archive_husk_pg_gap_is_transient(rejected):
                    errors.append(archive_husk_pg_gap_error(
                        key, name, rejected, husk_gap_retry, second_pass=True))
                elif ARCHIVE_HUSK_SIGNATURE in rejected.lower():
                    print(f"WARNING: {key}/{name}: coque d'archive vide "
                          f"ignoree (seconde passe) "
                          f"({archive_detail_excerpt(rejected)}) — sans "
                          f"contenu, rien a lire : non bloquant",
                          file=sys.stderr)
                else:
                    errors.append(f"{key}/{name}: rejet serveur (seconde "
                                  f"passe) ({archive_detail_excerpt(rejected)})")
                continue
            archive_text = tool_result_text(archive_result)
            if archive_text is None:
                errors.append(f"{key}/{name}: lecture archive sans contenu "
                              f"(seconde passe, relance incluse)")
                continue
            # #4981 : meme relance bornee que la fenetre (PG muet sur cette
            # lecture = absence non etablie).
            archive_text, pg_gap_retry = archive_text_after_pg_gap_retry(
                call, key, name, archive_text, url, bearer, timeout=timeout,
                budget=archive_budget, second_pass=True)
            try:
                archived = entries_from_archive_json(archive_text)
            except ValueError as exc:
                lowered = str(exc).lower()
                if archive_husk_pg_gap_is_transient(lowered):
                    errors.append(archive_husk_pg_gap_error(
                        key, name, str(exc), pg_gap_retry, second_pass=True))
                    continue
                if ARCHIVE_HUSK_SIGNATURE in lowered:
                    print(f"WARNING: {key}/{name}: coque d'archive vide "
                          f"ignoree (seconde passe) ({exc}) — sans contenu, "
                          f"rien a lire : non bloquant", file=sys.stderr)
                    continue
                # #4981 : meme diagnostic que la fenetre — illisible sur le
                # miroir du serveur, ou absent ; meme verdict (erreur).
                if ARCHIVE_UNREADABLE_SIGNATURE in lowered:
                    errors.append(archive_window_unreadable_error(
                        key, name, str(exc), second_pass=True))
                elif archive_pg_gap_is_transient(exc):
                    errors.append(archive_window_pg_gap_error(
                        key, name, str(exc), pg_gap_retry, second_pass=True))
                elif ARCHIVE_ABSENT_SIGNATURE in lowered:
                    errors.append(archive_window_absent_error(
                        key, name, str(exc), second_pass=True))
                else:
                    errors.append(f"{key}/{name}: enveloppe archive "
                                  f"inexploitable (seconde passe) ({exc})")
                continue
            found = [entry for entry in archived if is_repaired(entry)]
            closures.extend(found)
            known = live_closures + closures
            # #4746 : une fermeture SCOPEE ne ferme que ce qu'elle nomme —
            # la seconde passe ne doit pas tenir un poste pour clos sur la
            # seule presence d'un `[REPAIRED]` de sa lane.
            remaining = [
                entry for entry in remaining
                if not any(lane_identity(closure["lane"])
                           == lane_identity(entry["lane"])
                           and closure["ts"] > entry["ts"]
                           and repair_closes(closure, entry)
                           for closure in known)]
    return closures, errors


def archive_names_from_listing(result):
    """Noms de fichiers d'archives depuis un `read_archive` sans fichier, ou
    None si illisible (fail-closed #4643 : un listing illisible ne se sert
    JAMAIS comme « aucune archive » — ce serait rouvrir le faux negatif que
    ce lecteur ferme). Une liste VIDE est legitime (dashboard sans archive)
    et se distingue de None.
    """
    text = tool_result_text(result)
    if text is None:
        return None
    try:
        payload = leading_json(text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("success") is False:
        return None
    archives = payload.get("archives")
    if not isinstance(archives, list):
        return None
    return [a for a in archives if isinstance(a, str) and a]


def archive_listing_pg_window(result):
    """Fenetre PG declaree par un LISTING d'archives (`pgArchiveWindow`,
    dashboard.ts:12954), ou None quand le listing ne la declare pas.

    #4981 : le listing peut etre rendu AVEC `pgArchiveWindow: timeout|error`
    — PG muet sur CE listing, seuls les fichiers locaux sont listes, les
    lots servis par PG ne le sont pas. Une liste de noms ainsi obtenue est
    PARTIELLE et ne peut pas servir de « fenetre complete » (fail-open
    mesure par web1 le 29/11 : la passe rendait un verdict 0/2/3 complet
    alors que des archives lui echappaient). 'no-url' n'est PAS transitoire
    (siege sans capacite PG) : il est rendu tel quel, la relance ne peut rien
    changer.
    """
    text = tool_result_text(result)
    if text is None:
        return None
    try:
        payload = leading_json(text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    window = payload.get("pgArchiveWindow")
    if not isinstance(window, str) or not window:
        return None
    return window


def archive_listing_pg_window_is_transient(window):
    """La fenetre PG du listing est-elle TRANSITOIRE (relance utile) ?

    `timeout`/`error` : PG muet sur ce listing, il peut repondre a la
    relance. `no-url` : ce siege n'a pas de capacite PG — deterministe.
    """
    return window in ARCHIVE_PG_WINDOW_TRANSIENT


def unrecognized_headers(text):
    """Lignes qui RESSEMBLENT a un entete intercom sans matcher ENTRY_RE
    (review Hermes 04/11, reserve 2) : un `#### [ts] lane` ou un `### [x] y`
    d'un client au format derive est aujourd'hui silencieusement invisible --
    ni entree, ni erreur. Une ligne proche mais non reconnue est signalee :
    le contrat « un dashboard illisible n'est pas un dashboard propre »
    couvre le parse autant que l'IO.

    Deux limites, mesurees :
      - le motif ne vise qu'un crochet HORODATE : le motif large attrapait
        `## [WAKE-CLAUDE] myia-po-2023`, forme legitime du dashboard
        (wake-claude-routing.md autorise le tag en header markdown) -- chaque
        dashboard portant un WAKE aurait ete signale (review ai-01 04/11) ;
      - un bloc de code cloture n'est pas un entete : un exemple de format
        cite dans une review ou une doc etait compte comme entree invisible
        (review ai-01 04/11, note non bloquante). Les DEUX caracteres de
        cloture existent en Markdown (``` et ~~~) et un bloc ne se clot que
        par son caractere OUVRANT, seul sur la ligne (CommonMark) : suivre un
        seul toggle laissait les blocs ~~~ scans (faux positif) et un ```
        cite DANS un bloc ~~~ desynchronisait le suivi -- tout ce qui
        suivait etait laisse en « dans le bloc » (faux negatif).
      - une cloture plus COURTE que son ouverture n'en est pas une : apres
        #4556, la seule comparaison de caractere fermait un bloc ``` sur une
        ligne d'un ou deux backticks (donc sur du contenu legitime, une
        citation d'inline code par exemple). Tout ce qui suivait etait
        rescanne : un en-tete cite APRES cette fausse cloture produisait un
        faux positif, seul sens d'erreur possible ici (jamais un faux exit 0).
        CommonMark exige une cloture d'au moins la longueur de l'ouverture ;
        la longueur est donc memorisee a l'ouverture (grain #4517, ai-01
        05/11, spec c.6651348721).
    """
    hits = []
    fence = None  # caractere du bloc ouvert ('`' ou '~') ; None = hors bloc
    open_len = 0  # longueur du bloc ouvert : une cloture plus courte est du contenu
    for line in text.splitlines():
        stripped = line.strip()
        if fence is None:
            if stripped.startswith("```"):
                fence = "`"
                open_len = len(stripped) - len(stripped.lstrip("`"))
                continue
            if stripped.startswith("~~~"):
                fence = "~"
                open_len = len(stripped) - len(stripped.lstrip("~"))
                continue
            if NEAR_HEADER_RE.match(line) and not ENTRY_RE.match(line):
                hits.append(line.strip())
        elif (stripped and set(stripped) == {fence}
                and len(stripped) >= open_len):
            fence = None  # cloture : meme caractere, seul, au moins aussi longue
    return hits


_JSON_DECODER = json.JSONDecoder()


def leading_json(text):
    """La valeur JSON en TETE du texte d'outil ; leve ValueError/TypeError
    si le texte ne commence pas par du JSON.

    #4517 (reouverte 11/11) : l'hote RSM ajoute des pieds de page APRES
    l'enveloppe -- `[NOTIF] N message(s) non lu(s)...`, `[⏱ roosync_dashboard
    NNNms]`. Un `json.loads` du texte entier levait « Extra data » : listing
    illisible, store declare injoignable, repli miroir G: -- le miroir ne
    recoit plus les appends depuis le cut #4131, donc chaque [REPAIRED]
    poste depuis etait invisible et l'organe sonnait une escalade fermee.
    On lit la valeur de tete et on ignore la suite, quelle qu'elle soit.
    """
    if not isinstance(text, str):
        raise TypeError("texte d'outil non chaine")
    payload, _end = _JSON_DECODER.raw_decode(text.lstrip())
    return payload


def entries_from_store_json(text):
    """Entrees depuis l'enveloppe JSON d'un `read` store, ou None.

    Review ai-01 04/11 (MUST) : le `read` PG en markdown passe par
    `buildMarkdownOutput` (`dashboard.ts:7380`), qui emet l'entete et le corps
    mais **aucune ligne `[tags: ...]`**. Une lane qui declare par l'API
    canonique -- `append(tags=["DEGRADED"])`, corps en prose -- etait donc
    invisible : `tags=[]`, `is_degraded=False`, exit 0, silence. Or c'est la
    forme que le harnais documente ; l'organe lisait le RENDU en croyant lire
    la source.

    Le JSON porte `data.intercom.messages[].tags` (`dashboard-schemas.ts:61`),
    deja tronque a `intercomLimit` par le serveur (`dashboard.ts:7573`), donc
    la fenetre lue est celle que la couverture verifie. On lit la source.

    Review ai-01 04/11 (SHOULD-2) : le champ `tags` NE SUFFIT PAS. `append`
    ne derive pas les tags du contenu (`dashboard.ts:8194`), or `README.md:226`
    documente la declaration « par la ligne `[tags: ... DEGRADED ...]` » ecrite
    DANS le corps. Servie par le store, cette forme n'a donc aucun tag dans son
    champ : avant ce correctif elle declarait par le chemin markdown et se
    taisait par le chemin JSON -- une declaration qui produit le silence, dans
    la famille meme que ce module existe pour fermer. Les tags du corps sont
    donc UNIS a ceux du champ, par la fonction qui sert aussi le miroir : le
    meme corps doit rendre le meme verdict sur les deux surfaces.

    Rend None si le texte n'est pas du JSON du tout (hote ancien, `format`
    ignore) : la, et seulement la, le repli markdown est legitime -- une sonde
    ne suppose pas que son interlocuteur a la version qu'elle lit.

    Review ai-01 04/11 (SHOULD-1) : toute autre forme levee est une ERREUR
    D'INSTRUMENT, pas un repli. Une enveloppe `{"success": false}` est ce que
    rend `handleRead` quand le store est inaccessible (`dashboard.ts:7542`),
    quand le dashboard n'existe pas (`:7573`) ou quand la section est invalide
    (`:7602`) -- sans `isError`. La traiter comme « pas du JSON » la faisait
    relire en markdown, qui n'y trouve aucune entree : exit 0, « aucune
    escalade », sur une lecture qui n'a jamais eu lieu.
    """
    try:
        payload = leading_json(text)
    except (TypeError, ValueError):
        return None  # pas du JSON : hote ancien, le repli markdown est du
    if not isinstance(payload, dict):
        raise ValueError("enveloppe JSON sans objet racine")
    if payload.get("success") is False:
        # #4954 : `handleRead` porte le motif de TOUTES ses enveloppes d'echec
        # dans `message` (magasin inaccessible l. ~8991, dashboard introuvable
        # + magasin inaccessible l. ~9022, dashboard introuvable l. ~9034) et
        # ne remplit jamais `error`. Ne lire que `error` affichait donc tout
        # echec de lecture d'un dashboard actif « sans motif » et jetait la
        # seule preuve disponible -- le jumeau archive lit deja les deux
        # champs (#4929, l. 1262).
        detail = payload.get("error") or payload.get("message") or "sans motif"
        raise ValueError(f"enveloppe en echec ({detail})")
    data = payload.get("data")
    intercom = data.get("intercom") if isinstance(data, dict) else None
    messages = intercom.get("messages") if isinstance(intercom, dict) else None
    if not isinstance(messages, list):
        raise ValueError("enveloppe sans data.intercom.messages[]")
    return entries_from_messages(messages)


def entries_from_messages(messages):
    """Entrees depuis une liste `messages[]` serveur — extraction PARTAGEE par
    le store vivant et les archives (#4643) : le meme corps doit rendre le
    meme verdict sur les TROIS surfaces (miroir, store, archive), sinon une
    forme declaree sur l'une serait muette sur l'autre — exactement la famille
    SHOULD-2 que l'union ci-dessous a fermee entre miroir et store.
    """
    entries = []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("message store non objet")
        author = message.get("author") or {}
        machine = author.get("machineId") or ""
        workspace = author.get("workspace") or ""
        lane = "|".join(part for part in (machine, workspace) if part)
        raw_tags = message.get("tags") or []
        if not isinstance(raw_tags, list):
            raise ValueError("champ tags non liste")
        stamp = message.get("timestamp")
        if not isinstance(stamp, str) or not stamp:
            # Un horodatage non-chaine levait un AttributeError qui echappait
            # au `except ValueError` de l'appelant (review ai-01 04/11, NIT) :
            # il sortait en trace, sans le message d'erreur d'instrument.
            raise ValueError(f"horodatage absent ou non-chaine ({stamp!r})")
        content = message.get("content") or ""
        if not isinstance(content, str):
            raise ValueError("corps de message non-chaine")
        identifier = message.get("id")
        entries.append({
            "ts": parse_ts(stamp),
            "lane": lane,
            "body": content,
            # #4746 : le messageId du store est un marqueur de portee possible.
            "id": identifier if isinstance(identifier, str) and identifier else None,
            # Union : le champ (API canonique) ET le corps (forme documentee).
            "tags": ({t.strip().lower() for t in raw_tags
                      if isinstance(t, str) and t.strip()}
                     | tags_from_text(content)),
        })
    return entries


def entries_from_archive_json(text):
    """Entrees depuis l'enveloppe JSON d'un `read_archive` fichier (#4643) —
    miroir exact d'`entries_from_store_json` pour la forme `archiveData` : le
    serveur sert les messages archives dans le MEME format IntercomMessage que
    le vivant, lus depuis le fichier .md pose par la condensation.

    Pas de repli markdown ici : `read_archive` n'a jamais servi de corps nu sur
    ce transport, une reponse non-JSON est une erreur d'instrument (levee),
    jamais un « dashboard propre ».

    Limite HERITEE, corrigee cote writer (#4643) : les archives ecrites
    AVANT le correctif ne serialisaient pas la ligne `[tags: ...]` — une
    declaration faite UNIQUEMENT par le parametre `tags` de l'API (sans token
    ni ligne `[tags:]` dans le corps) y perd son tag en etant archivee. Le
    writer corrige (`buildArchiveMessagesMarkdown`) EMET la ligne, et
    `read_archive` la remonte dans le champ `tags` en epurant le contenu ;
    l'union champ + tags du corps (entries_from_messages) rend ce lecteur
    robuste aux DEUX formes. Les archives legacy restent muettes pour les
    declarations API-seules : la fenetre vivante couvre les declarations
    fraiches ; l'echeance (2 cycles) reste bornee par elle.
    """
    try:
        payload = leading_json(text)
    except (TypeError, ValueError):
        raise ValueError("reponse archive non-JSON (pas de repli pour read_archive)")
    if not isinstance(payload, dict):
        raise ValueError("enveloppe archive sans objet racine")
    if payload.get("success") is False:
        # c.458 : le serveur porte son motif dans `message` (ENOENT :
        # « Archive '<nom>' introuvable ») ; ne lire que `error` rendait tout
        # echec « sans motif » et effacait la seule preuve disponible.
        detail = payload.get("error") or payload.get("message") or "sans motif"
        raise ValueError(f"enveloppe archive en echec ({detail})")
    archive_data = payload.get("archiveData")
    if not isinstance(archive_data, dict):
        raise ValueError("enveloppe sans archiveData")
    messages = archive_data.get("messages")
    if not isinstance(messages, list):
        raise ValueError("enveloppe sans archiveData.messages[]")
    return entries_from_messages(messages)


def tool_result_text(result):
    """Texte du contenu d'un resultat MCP, ou None si inutilisable."""
    if not isinstance(result, dict):
        return None
    content = result.get("content")
    if isinstance(content, list) and content and isinstance(content[0], dict):
        return content[0].get("text")
    return None


def archive_rejected_text(result):
    """Texte du rejet serveur (isError) rendu par le transport (#4643),
    ou None. Contrat : avec return_rejected_text=True, call_dashboard_tool
    rend une str SI ET SEULEMENT SI la lecture a ete rejettee en isError —
    le rejet deterministe ne se relance pas, il se classifie."""
    return result if isinstance(result, str) else None


# #5002 : le census du journal. L'organe est sans etat et lit le vif plus les
# archives des 48 dernieres heures : une declaration dont la derniere copie
# vit dans une archive plus vieille SORTAIT de la lecture - plus comptee, plus
# sonnee, sans un mot. Le journal PG est l'enregistrement permanent derriere
# cette fenetre glissante ; l'action `census` (RSM) en rend les lignes marquees,
# de n'importe quel age (mesure 29/11 : 136 307 lignes, 193-373 ms, 700 lignes
# marquees). Le store ne decide de rien : les closures restent resolues par la
# logique unique de l'organe.
#
# Cle par cle, jamais en un appel global (mesure 29/11, store reel) : la
# reponse globale faisait 300 075 caracteres, le serveur tronque toute sortie
# d'outil a 300 000 et y colle un marqueur - JSON casse, l'organe comptait un
# dashboard illisible, sortait 1 et la sonnerie ne partait plus sur aucun
# siege. Cle par cle sur les 95 cles listees : 2,5 s, 843 lignes, aucune
# troncature (la plus lourde : 246 890 caracteres).
#
# Une cle seule peut depasser le plafond (mesure 29/11 15:2xZ, build
# `8848e0eb` qui lit aussi le jeton de tete : `workspace-roo-extensions` =
# 300 080 caracteres). Elle se lit alors en PAGES : les lignes completes de la
# page tronquee (263 sur la premiere), puis `since` = l'horodatage de la
# derniere - le serveur filtre `created_at >= since` (inclusif) et trie
# `created_at ASC, id ASC`, donc la ligne frontiere revient et se dedoublonne
# par id, rien ne tombe entre deux pages.
CENSUS_TAGS = ("degraded", "repaired")

# Ce que le serveur colle a la fin d'une sortie qui depasse son plafond
# (server-helpers.ts) : la reponse n'est plus du JSON, mais ce n'est pas un
# instrument casse - c'est une cle trop lourde pour un appel. L'hote ajoute
# ENSUITE ses pieds de page, une ligne chacun commencant par `[` (`[NOTIF] ...`,
# `[⏱ roosync_dashboard 33ms]`) : ancre en fin de texte sans eux, le marqueur
# n'etait plus reconnu (mesure 29/11) - la cle tombait en erreur d'instrument
# et l'organe sortait 1 sur chaque siege.
_CENSUS_TRUNCATED = re.compile(
    r"--- OUTPUT TRUNCATED AT \d+ CHARACTERS ---(?:[ \t]*\r?\n\s*\[[^\n]*)*\s*$")

# Borne de pagination par cle (le budget de temps reste la borne de la passe).
CENSUS_MAX_PAGES = 20

# Le census ne vaut que s'il voit les DEUX formes de declaration que
# l'organe accepte (is_declaration) : le tag ET le jeton de tete du corps.
# Mesure 29/11 sur la fenetre lue (95 cles, 5 851 entrees) : 97 reparations
# sur 215 et 32 declarations sur 75 n'ont PAS de tag, seulement le jeton.
# Un census qui ne lit que la colonne `tags` rendait la declaration taguee
# d'il y a dix jours sans la reparation non taguee qui la fermait : 107
# echeances depassees (18 sur la fenetre seule), sans pouvoir dire lesquelles
# etaient fausses, auraient sonne le user. Le
# serveur annonce qu'il lit aussi le jeton de tete par `leadingTokens: true` ;
# sans cette annonce, le census n'est pas servi et la fenetre reste la seule
# lecture - le verdict d'avant, sans fausse sonnerie.
CENSUS_CAPABILITY = "leadingTokens"


class CensusIncomplete(Exception):
    """Census servi par un serveur qui ne lit pas le jeton de tete."""


# Cle par cle multiplie l'exposition au timeout par le nombre de cles (95 ×
# 10 s sur un store qui ne repond plus) : passe ce budget, les cles restantes
# sont NOMMEES non servies au lieu d'immobiliser le cycle.
CENSUS_TIME_BUDGET_S = 60.0

# Le budget fixe ne suffit pas hors LAN (mesures 29/11 sur 95 cles) : 19 cles
# non lues a chaque passe sur web2 (~0,78 s par appel), 14 sur web1 - pour
# elles, le trou de #5002 restait ouvert. Le budget se DERIVE du nombre de
# cles, plancher 60 s : po-2027, le siege mesure le plus lent (1 171 appels en
# 30 min 23 s, ~1,56 s par appel, p95 2,9 s), lit 95 cles en ~150 s ; 2,5 s
# par cle en laissent ~85 pour les pages et la queue lente. Store mort (un
# timeout de 10 s par cle) : la passe s'arrete a ~2,5 s × cles + un timeout.
CENSUS_PER_KEY_BUDGET_S = 2.5


def census_scaled_budget_enabled():
    """Kill-switch `ORGAN_CENSUS_SCALED_BUDGET=0` : budget fixe de
    CENSUS_TIME_BUDGET_S - le budget derive du nombre de cles est le DEFAUT."""
    return os.environ.get("ORGAN_CENSUS_SCALED_BUDGET", "1").strip().lower() not in (
        "0", "false", "no", "off")


def census_time_budget(key_count):
    """Budget de la passe du census pour `key_count` cles."""
    if not census_scaled_budget_enabled():
        return CENSUS_TIME_BUDGET_S
    return max(CENSUS_TIME_BUDGET_S, CENSUS_PER_KEY_BUDGET_S * key_count)


def census_enabled():
    """Kill-switch `ORGAN_CENSUS=0` - le correctif est le DEFAUT."""
    return os.environ.get("ORGAN_CENSUS", "1").strip().lower() not in (
        "0", "false", "no", "off")


def census_paging_enabled():
    """Kill-switch `ORGAN_CENSUS_PAGING=0` : une cle tronquee redevient une
    cle NOMMEE non servie, sans pages - la pagination est le DEFAUT."""
    return os.environ.get("ORGAN_CENSUS_PAGING", "1").strip().lower() not in (
        "0", "false", "no", "off")


def census_arguments(tags=CENSUS_TAGS, key=None, since=None):
    """Arguments de l'appel census (tags vus par le store en minuscules).

    Avec `key`, l'identite de la cle - la MEME que celle du `read` : un census
    type=workspace sans `workspace` lirait le dashboard DU SIEGE, pas celui de
    la cle (meme piege que #4517 pour `machineId`). `since` : borne basse
    inclusive d'une page. `maxChars: 0` : toutes les lignes (#5342 : le census
    est borne par defaut) ; au-dela du plafond de sortie du serveur, l'organe
    pagine lui-meme (`_CENSUS_TRUNCATED`)."""
    arguments = {"action": "census", "tags": list(tags), "maxChars": 0}
    if key is not None:
        identity = read_arguments_for_key(key, 0)
        for field in ("type", "machineId", "workspace"):
            if field in identity:
                arguments[field] = identity[field]
    if since is not None:
        arguments["since"] = since
    return arguments


_CENSUS_SERVED_HEAD = re.compile(r'\s*\{\s*"success"\s*:\s*true\b')
_CENSUS_MESSAGES_OPEN = re.compile(r'"messages"\s*:\s*\[')


def census_page_rows(text):
    """(#5002) Les lignes COMPLETES d'une page census tronquee, dans l'ordre
    du serveur, ou None si la page ne se lit pas comme un census servi.

    Chaque ligne est un objet JSON decode en entier : la ligne coupee par le
    plafond ne se decode pas et arrete la lecture, elle n'est jamais rendue a
    moitie. Rien n'est infere de ce que la page ne porte plus (`leadingTokens`
    est apres `messages` et tombe avec la coupure) : la capacite se verifie
    sur la derniere page, complete."""
    if not isinstance(text, str) or not _CENSUS_SERVED_HEAD.match(text):
        return None
    opening = _CENSUS_MESSAGES_OPEN.search(text)
    if opening is None:
        return None
    rows = []
    position = opening.end()
    while True:
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        if position >= len(text) or text[position] == "]":
            break
        try:
            row, position = _JSON_DECODER.raw_decode(text, position)
        except ValueError:
            break
        if not isinstance(row, dict):
            return None
        rows.append(row)
    return rows


def _census_row_identity(row):
    identifier = row.get("id")
    if identifier:
        return str(identifier)
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


def entries_from_census_json(text):
    """(#5002) (entrees, None) depuis l'enveloppe d'un census SERVI, ou
    (None, motif) quand le store dit ne pas l'avoir servi. Une enveloppe
    servie mais inexploitable leve ValueError : c'est une erreur d'instrument,
    jamais « aucune declaration ». Une enveloppe servie sans `leadingTokens`
    leve CensusIncomplete : le census est alors non servi, sans exit 1."""
    messages, motif = census_messages_from_json(text)
    if messages is None:
        return None, motif
    return census_entries(messages), None


def census_entries(messages):
    entries = entries_from_messages(messages)
    for entry in entries:
        # Le journal n'a pas de fenetre : cette copie ne sortira jamais de la
        # lecture, donc la declaration n'a pas de date de sortie a annoncer.
        entry["census"] = True
    return entries


def census_messages_from_json(text):
    """(#5002) (messages, None) d'une enveloppe census servie, ou
    (None, motif) - memes refus que `entries_from_census_json`."""
    try:
        payload = leading_json(text)
    except (TypeError, ValueError):
        raise ValueError("reponse census non-JSON (pas de repli)")
    if not isinstance(payload, dict):
        raise ValueError("enveloppe census sans objet racine")
    if payload.get("success") is not True:
        motif = (payload.get("pgCensusWindow") or payload.get("message")
                 or "sans motif")
        return None, str(motif)
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise ValueError("enveloppe census sans messages[]")
    if payload.get(CENSUS_CAPABILITY) is not True:
        raise CensusIncomplete(
            "le serveur ne lit que la colonne tags, pas le jeton de tete du "
            "corps : une reparation non taguee resterait invisible et sa "
            "declaration sonnerait a tort")
    return messages, None


def read_journal_census(call, url, bearer, timeout=10.0, tags=CENSUS_TAGS,
                        keys=(), time_budget=None, clock=time.monotonic,
                        since=None, max_pages=CENSUS_MAX_PAGES):
    """(#5002) (entrees, rapport) du census, lu cle par cle sur `keys` (les
    cles listees par le store). `rapport` = {served, keys, unserved, ...}.

    UN essai par cle, hors relance : un siege au build anterieur refuse
    l'action (rejet deterministe) - le premier refus arrete la passe, la
    relance a timeout etendu immobiliserait ~95 s a chaque cycle pour une
    reponse qui ne changera pas. Une cle muette, non servie par PG ou trop
    lourde pour un appel est NOMMEE dans `unserved` et les autres cles restent
    lues. Non servi n'est JAMAIS « aucune declaration » : l'appelant en
    avertit et garde son verdict. Seule une enveloppe servie mais
    inexploitable est une erreur d'instrument.

    Une cle trop lourde pour un appel se lit en pages (`since`), et ne compte
    que si sa DERNIERE page est complete et annonce `leadingTokens` : une page
    manquante rend la cle non servie, jamais une liste plus courte.

    #5104 — deux bornes optionnelles, pour un appelant qui lit UNE cle sur un
    horizon date : `since` (ISO-8601) est la borne basse inclusive de la
    PREMIERE page de chaque cle, None relit tout le journal ; `max_pages` est
    le plafond de pages par cle. Sans eux, la passe lit ce qu'elle lisait.
    """
    keys = list(keys)
    bound = since
    budget = census_time_budget(len(keys)) if time_budget is None else time_budget
    paging = census_paging_enabled()
    entries = []
    unserved = []
    paged = {}
    started = clock()

    def elapsed():
        return round(clock() - started, 3)

    for index, key in enumerate(keys):
        if clock() - started > budget:
            rest = keys[index:]
            unserved.append(f"{len(rest)} cle(s) non lue(s), budget de "
                            f"{budget:.0f} s epuise ({', '.join(rest[:5])}"
                            f"{', ...' if len(rest) > 5 else ''})")
            break
        since = bound
        seen = set()
        rows_read = []
        pages = 0
        outcome = None
        while True:
            pages += 1
            result = call(census_arguments(tags, key, since), url, bearer,
                          timeout=timeout, return_rejected_text=True)
            if isinstance(result, str):
                excerpt = " ".join(result.split())[:160]
                return [], {"served": False, "elapsed_s": elapsed(),
                            "keys": len(keys),
                            "reason": f"action refusee par le serveur ({excerpt})"}
            page_note = f", page {pages}" if pages > 1 else ""
            text = tool_result_text(result)
            if text is None:
                outcome = f"{key} (transport muet{page_note})"
                break
            try:
                messages, motif = census_messages_from_json(text)
            except CensusIncomplete as exc:
                # Propriete du build serveur, pas de la cle : la passe s'arrete.
                return [], {"served": False, "elapsed_s": elapsed(),
                            "keys": len(keys), "reason": str(exc)}
            except ValueError as exc:
                if not _CENSUS_TRUNCATED.search(text[-2000:]):
                    return [], {"served": False, "elapsed_s": elapsed(),
                                "keys": len(keys),
                                "instrument_error": f"{key} : {exc}"}
                rows = census_page_rows(text) if paging else None
                fresh = [row for row in (rows or [])
                         if _census_row_identity(row) not in seen]
                since = fresh[-1].get("timestamp") if fresh else None
                stop = ""
                if paging and not fresh:
                    stop = f", aucune ligne complete nouvelle en page {pages}"
                elif paging and not (isinstance(since, str) and since):
                    stop = f", ligne sans horodatage en page {pages}"
                elif paging and pages >= max_pages:
                    stop = f", {pages} pages sans fin"
                elif paging and clock() - started > budget:
                    stop = f", budget de {budget:.0f} s epuise en page {pages}"
                if not paging or stop:
                    outcome = (f"{key} (census tronque au plafond de sortie "
                               f"du serveur, {len(text)} car.{stop})")
                    break
                for row in fresh:
                    seen.add(_census_row_identity(row))
                rows_read.extend(fresh)
                continue
            if messages is None:
                outcome = f"{key} (journal PG non servi{page_note} : {motif})"
                break
            rows_read.extend(row for row in messages
                             if not isinstance(row, dict)
                             or _census_row_identity(row) not in seen)
            break
        if outcome is not None:
            unserved.append(outcome)
            continue
        entries.extend(census_entries(rows_read))
        if pages > 1:
            paged[key] = pages
    report = {"served": not unserved and bool(keys), "elapsed_s": elapsed(),
              "keys": len(keys), "count": len(entries), "unserved": unserved}
    if paged:
        report["paged"] = paged
    if not keys:
        report["reason"] = "aucune cle listee par le store"
    elif unserved:
        report["reason"] = (f"{len(unserved)} cle(s) sur {len(keys)} non "
                            f"servie(s) : " + " ; ".join(unserved))
    return entries, report


def archive_window_husk_error(key, name, detail):
    """#4796 : erreur de mesure partielle pour une archive de la FENETRE
    rejetee « frontmatter manquant ».

    Depuis un siege, le vide n'est pas une preuve de coque : un fichier
    DriveFS encore en placeholder se rejette exactement comme une coque de
    0 octet (po-2024, 16/11 : archive de 18 messages, [REPAIRED] invisible,
    exit 2 fantome). L'instrument ne peut pas trancher : le rejet entre
    dans les erreurs, le fail-closed rend exit 1 et annule la sonnerie —
    jamais un verdict confiant sur une fenetre partiellement lue.

    #4804 : un nom que la regex ne date PAS n'est pas « de la fenetre » —
    il est conserve faute de preuve d'anciennete, c'est tout ce que
    l'instrument sait en dire. Le rapport le nomme « non datable » au lieu
    de pretendre une appartenance etablie ; le verdict ne change pas.
    """
    dated = archive_name_stamp(name) is not None
    window_label = ("archive de la fenetre" if dated else
                    "archive non datable (nom sans horodatage, conservee "
                    "faute de preuve d'anciennete, #4804)")
    return (f"{key}/{name}: {window_label} rejetee (frontmatter "
            f"manquant) ({archive_detail_excerpt(detail)}) — coque vide OU archive fraiche "
            f"mal hydratee (placeholder DriveFS, #4796) : un [REPAIRED] ou "
            f"une escalade archivee serait invisible ; mesure partielle")


def archive_window_absent_error(key, name, detail, second_pass=False):
    """c.458 (po-2024, 26/11) : nom servi par le listing, fichier ABSENT du
    miroir de CE siege — troisieme issue, distincte de la coque (#4796) et de
    « lecture sans contenu ».

    Le transport n'est pas en cause : il a repondu, et il a dit exactement ce
    qui manque (« introuvable », branche ENOENT de `read_archive`). Mesure
    po-2024 : 9 lots de condensation en 30 h pour `workspace-roo-extensions`,
    2 fichiers `.md` sur le miroir local, les 7 autres en PG seulement — la
    condensation ecrit son archive sur le siege qui la FAIT, et le nom ne
    voyage pas avec elle partout (DriveFS, par siege). Le nom est donc listé
    sans fichier lisible derriere : un [REPAIRED] ou une escalade archivee
    dans ce lot est invisible d'ici. Verdict inchange — lecture partielle,
    exit 1, sonnerie annulee ; seul le DIAGNOSTIC devient exact, pour arreter
    d'envoyer les sieges reparer un transport sain.

    #4981 (po-2024, 28/11) : `read_archive` s'execute sur le SERVEUR qui
    repond — via le proxy, c'est le hub, pas le siege qui lance l'organe.
    Mesure : les 103 noms « absents » etaient presents et lisibles sur le
    miroir de po-2024, illisibles sur celui du hub. Le libelle nomme donc le
    miroir du serveur qui a repondu.

    `second_pass` : la seconde passe (#4643, archives anterieures a la
    fenetre) emploie le meme diagnostic — mesure po-2023/po-2028 28/11 : 88
    des 103 erreurs venaient d'elle, sous le libelle « enveloppe archive
    inexploitable ».
    """
    where = " (seconde passe)" if second_pass else ""
    return (f"{key}/{name}: archive declaree par le listing{where} mais "
            f"ABSENTE du miroir du serveur qui a repondu ({archive_detail_excerpt(detail)}) — nom liste "
            f"sans fichier : la condensation ecrit le .md sur le siege qui la "
            f"fait, read_archive ne lit que le miroir de son serveur ; un "
            f"[REPAIRED] ou une escalade archivee serait invisible ; mesure "
            f"partielle, transport non en cause")


def archive_pg_gap_is_transient(detail):
    """#4981 (web1, 29/11) : ce « introuvable » repose-t-il sur une fenetre PG
    partielle ? Vrai seulement si le serveur a dit « FENÊTRE PARTIELLE » (PG
    muet sur cette lecture). « FENÊTRE LOCALE » (siege sans capacite PG : la
    relance ne peut rien changer) ne porte pas cette note — le serveur n'en
    emet qu'une — et reste hors de la relance.

    A tester AVANT la signature d'absence, que la note accompagne toujours.
    """
    lowered = str(detail).lower()
    return (ARCHIVE_ABSENT_SIGNATURE in lowered
            and ARCHIVE_PG_GAP_SIGNATURE in lowered)


def archive_listing_after_pg_gap_retry(call, key, listing, url=None,
                                       bearer=None, timeout=None, budget=None):
    """#4981 : relance UNE fois un LISTING d'archives dont la fenetre PG est
    partielle ('timeout' | 'error') — le serveur qui a repondu n'a pas pu
    lire PG jusqu'au bout, il ne liste que ses fichiers locaux (archiveGapNote,
    dashboard.ts). Rend (names, gap_note).

    `names` : ceux de la relance des qu'elle etablit quelque chose — listing
    complet (fenetre 'complete', non declaree, ou 'no-url' : deterministe),
    ou partial SANS fenetre transitoire. Sinon ceux d'origine : l'appelant
    declarera la mesure partielle et continuera sur ce qu'il voit.

    `gap_note` : None quand la fenetre est etablie ; sinon ce que la relance
    a fait — « relance non tentee : budget d'archives epuise », « relance
    illisible », « fenetre toujours partielle apres relance bornee » — pour
    que le libelle ne pretend jamais plus que le geste.

    Fail-open avant cette garde (web1, constat 1 du 29/11) : la lecture
    relancait deja sa fenetre (#5004), le listing non — les lots servis par
    PG restaient invisibles et la passe rendait un verdict COMPLET sur une
    liste partielle. Un [REPAIRED] dans un lot non liste etait perdu, et une
    escalade fermee restait « overdue » : le silence en direction opposee de
    la classe corrigee par #5004.
    """
    names = archive_names_from_listing(listing)
    if names is None:
        return None, None
    window = archive_listing_pg_window(listing)
    if not archive_listing_pg_window_is_transient(window):
        return names, None
    if budget is not None and budget.check() is not None:
        return names, "relance non tentee : budget d'archives epuise"
    retry = call(read_archive_arguments_for_key(key), url, bearer,
                 timeout=timeout)
    retry_names = archive_names_from_listing(retry)
    if retry_names is None:
        return names, "relance illisible"
    if not archive_listing_pg_window_is_transient(
            archive_listing_pg_window(retry)):
        print(f"WARNING: {key}: listing d'archives a fenetre PG partielle, "
              f"complet a la relance — classe transitoire (#4981) : "
              f"aucun geste requis", file=sys.stderr)
        return retry_names, None
    return retry_names, "fenetre toujours partielle apres relance bornee"


def archive_text_after_pg_gap_retry(call, key, name, archive_text, url=None,
                                    bearer=None, timeout=None, budget=None,
                                    second_pass=False):
    """#4981 (web1, 29/11) : relance UNE lecture d'archive dont l'echec n'est
    pas etabli — « introuvable » portant une fenetre PG partielle, c'est-a-dire
    PG muet sur CETTE lecture. Rend `(texte_a_classer, note_de_relance)`.

    `texte_a_classer` : celui de la relance des qu'elle etablit quelque chose —
    archive servie (la chaine l'accepte), ou echec SANS la note (introuvable
    franc, illisible, coque : le second essai a tranche, la cause n'est plus
    transitoire). Sinon celui d'origine : la chaine le classe « presence non
    prouvee » (`archive_window_pg_gap_error`), jamais « absente ».

    `note_de_relance` dit ce que la relance a fait — « servie », « sans
    succes », « non tentee : budget d'archives epuise » — pour que le libelle
    ne pretende jamais plus que le geste. Le budget est demande AVANT la
    relance : une passe a bout de budget s'arrete de toute facon, une lecture
    de plus n'achete rien (#4951).

    Aucune relance sur un rejet isError (deterministe, cf.
    `archive_rejected_text`) ni sur une lecture servie du premier coup : seul
    le silence PG est transitoire, et il se mesure.
    """
    if archive_text is None:
        return None, None
    try:
        entries_from_archive_json(archive_text)
    except ValueError as exc:
        # #4981 constat 2 : en seconde passe, une coque portant la note de
        # fenetre partielle se relance aussi (dans la fenetre, toute coque
        # est deja une mesure partielle, sans relance).
        if not (archive_pg_gap_is_transient(exc)
                or (second_pass and archive_husk_pg_gap_is_transient(exc))):
            return archive_text, None
    else:
        return archive_text, None
    if budget is not None and budget.check() is not None:
        return archive_text, "non tentee : budget d'archives epuise"
    result = call(read_archive_arguments_for_key(key, archive_file=name),
                  url, bearer, timeout=timeout, return_rejected_text=True)
    retry_text = (None if archive_rejected_text(result) is not None
                  else tool_result_text(result))
    if retry_text is None:
        return archive_text, "sans succes"
    try:
        entries_from_archive_json(retry_text)
    except ValueError:
        return retry_text, "sans succes"
    print(f"WARNING: {key}/{name}: 'introuvable' portant une fenetre PG "
          f"partielle, puis archive lue a la relance"
          f"{' (seconde passe)' if second_pass else ''} — classe transitoire "
          f"(#4981) : aucun geste requis", file=sys.stderr)
    return retry_text, "servie"


def archive_window_pg_gap_error(key, name, detail, retry_note=None,
                                second_pass=False):
    """#4981 (web1, 29/11) : la lecture a echoue avec « introuvable » ET
    « fenetre PG partielle » — PG n'a pas repondu sur CETTE lecture, l'absence
    n'est donc pas etablie.

    Ce n'est pas la classe c.458 : la-bas le serveur avait regarde son miroir
    ET PG, et nomme un lot que ni l'un ni l'autre ne tient. Ici il n'a pas pu
    lire PG jusqu'au bout (delai depasse ou echec) : le lot peut exister et
    rester invisible. La relance bornee de l'organe est deja passee —
    `retry_note` dit ce qu'elle a fait. Verdict inchange — une fenetre non lue
    reste une lecture partielle (exit 1, sonnerie annulee) ; seul le libelle
    devient exact, pour ne plus envoyer chercher une absence que personne n'a
    mesuree. `second_pass` : voir `archive_window_absent_error`.
    """
    where = " (seconde passe)" if second_pass else ""
    return (f"{key}/{name}: archive NON LUE{where} — 'introuvable' sur le "
            f"miroir du serveur qui a repondu ET fenetre PG partielle sur cette "
            f"lecture ({archive_detail_excerpt(detail)}) : PG n'a pas repondu a temps ou a echoue, "
            f"le lot peut exister hors de portee du miroir ; relance bornee : "
            f"{retry_note or 'sans succes'} ; un [REPAIRED] ou une escalade "
            f"archivee serait invisible ; mesure partielle")


def archive_window_unreadable_error(key, name, detail, second_pass=False):
    """#4981 (ai-01, 28/11) : nom liste, fichier PRESENT sur le miroir du
    serveur qui repond, contenu NON SERVI — `stat` et l'ouverture passent, la
    lecture rend ENOENT (client de synchronisation qui liste un nom sans son
    contenu). Mesure ai-01 12:29Z puis 12:56Z : 1 215 archives sur 2 698, 49
    dashboards vivants sur 91, memes comptes. Le serveur le dit depuis
    jsboige-mcp-servers#1983 (note `illisible sur ce siège`, champ
    `localFile`).

    Ce n'est pas une absence : chercher l'archive ailleurs ou reparer le
    transport ne sert a rien, c'est le client de synchronisation du serveur
    qui ne rend pas le contenu. Verdict inchange — une fenetre non lue reste
    une lecture partielle (exit 1, sonnerie annulee) : un [REPAIRED] dans ce
    lot serait invisible d'ici. `second_pass` : voir
    `archive_window_absent_error`.
    """
    where = " (seconde passe)" if second_pass else ""
    # #4981 constat 3 : la note de fenetre PG s'empile derriere celle-ci ;
    # le libelle la nomme au lieu de la taire.
    pg_silent = (" ; PG s'est tu aussi sur cette lecture (fenetre PG "
                 "partielle) : le lot n'a pas pu etre servi depuis PG non plus"
                 if ARCHIVE_PG_GAP_SIGNATURE in str(detail).lower() else "")
    return (f"{key}/{name}: archive listee{where} mais ILLISIBLE sur le "
            f"miroir du serveur qui a repondu ({archive_detail_excerpt(detail)}) — fichier present, "
            f"contenu non servi par son client de synchronisation (stat ok, "
            f"lecture ENOENT), pas une absence{pg_silent} ; un [REPAIRED] ou une escalade "
            f"archivee serait invisible ; mesure partielle, transport non en "
            f"cause")


def archive_husk_pg_gap_error(key, name, detail, retry_note=None,
                              second_pass=False):
    """#4981 (web1, constat 2 du 29/11) : « frontmatter manquant » ET fenetre
    PG partielle, apres la relance bornee — la coque n'est pas etablie.

    Le fichier local est vide ou non hydrate, et PG s'est tu : le lot peut
    exister et rester invisible. Verdict : mesure partielle (exit 1, sonnerie
    annulee), jamais le WARN « coque vide, rien a lire ». `retry_note` dit ce
    que la relance a fait.
    """
    where = " (seconde passe)" if second_pass else ""
    return (f"{key}/{name}: coque NON ETABLIE{where} — 'frontmatter "
            f"manquant' ET fenetre PG partielle sur cette lecture "
            f"({archive_detail_excerpt(detail)}) : PG n'a pas repondu, le lot "
            f"peut exister hors du fichier local ; relance bornee : "
            f"{retry_note or 'sans succes'} ; un [REPAIRED] ou une escalade "
            f"archivee serait invisible ; mesure partielle")


def store_keys_from_listing(result):
    """Cles de dashboards depuis un `action: list`, ou None (fail-closed :
    une liste illisible ne se sert jamais comme « zero dashboard »).

    Une copie de conflit DriveFS (`machine-x (1)`) n'est pas un dashboard :
    la cle canonique `machine-x` porte le contenu, et le `read` de la copie
    echoue (« introuvable ») — mesure 03/12 sur web2, un seul fichier de
    conflit dans le listing suffisait a faire sortir les DEUX organes en
    echec (questions ouvertes exit 2, escalades exit 1). Le miroir fichier
    excluait deja ces copies (#4439) ; le listing store n'avait pas la garde.
    La copie n'est ecartee QUE si sa cle canonique figure dans le MEME
    listing : une copie sans canonique peut etre la seule matiere, et son
    echec doit rester visible (fail-closed)."""
    text = tool_result_text(result)
    if text is None:
        return None
    try:
        payload = leading_json(text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("success") is False:
        return None
    dashboards = payload.get("dashboards")
    if not isinstance(dashboards, list):
        return None
    keys = [d.get("key") for d in dashboards
            if isinstance(d, dict) and d.get("key")]
    if not keys:
        return None
    present = set(keys)
    kept = [k for k in keys
            if " (" not in k or k.split(" (", 1)[0] not in present]
    return kept or None


class ReadTelemetry:
    """#4729 (piste 2) : latence et fiabilite de CHAQUE lecture du store.

    Distinction « store lent » / « store mort » par des chiffres : classes
    ok/slow (seuil SLOW_READ_S) /failed, relances posees et recuperees,
    p50/p95/max en millisecondes. Rendu dans la sortie JSON (read_telemetry)
    et en une ligne stderr : un exit 1 sous charge doit etre diagnosable
    par les nombres seuls, sans relire le code ni rejouer la passe.
    """

    def __init__(self, slow_s=SLOW_READ_S, second_retry_budget=None):
        self.slow_s = slow_s
        # #4961 : None = defaut STORE_SECOND_RETRY_BUDGET_S (lu a l'appel) ;
        # <= 0 desactive la 2e relance (--second-retry-budget).
        self.second_retry_budget = second_retry_budget
        self.calls = 0
        self.failed = 0
        self.retried = 0
        self.recovered = 0
        self._latencies = []
        # #4729 recidive (18/11) : attribution par PHASE des lectures
        # muettes — le transport dit quelle phase MCP est morte ; l'agregat
        # rend le diagnostic sans rejouer la passe.
        self._muted_phases = {}       # phase -> nb de lectures muettes
        self._muted_phase_exc = {}    # "phase:Exception" -> nb
        self._muted_phase_max_ms = {}  # phase -> elapsed_ms max du defaut
        self._muted_no_phase = 0      # muettes sans telemetrie de phase
        # 2e relance espacee : compteurs PROPRES (la relance unique garde
        # son sens : « posee » puis « recuperee »). `second_skipped` dit
        # pourquoi une lecture est restee muette — sans lui, l'exit 1 qui
        # suit serait indechiffrable : « budget epuise » et « desactive »
        # ne se devinent pas du verdict.
        self.second_retried = 0
        self.second_recovered = 0
        self.second_skipped = 0
        self.second_disabled = 0
        self.second_exhausted = 0
        self._second_spent_s = 0.0

    def observe(self, seconds, result, telemetry=None):
        """Un appel transport termine : sa duree, et None s'il a echoue.

        #4729 recidive : la telemetrie du transport (si presente) dit
        QUELLE phase a muet l'appel — on l'agrege, un exit 1 sous charge
        se diagnostique par phase (establishment vs appel vs lecture)."""
        self.calls += 1
        if result is None:
            self.failed += 1
            failure = None
            if isinstance(telemetry, dict):
                failure = telemetry.get("failure")
            if isinstance(failure, dict) and failure.get("phase"):
                phase = str(failure["phase"])
                self._muted_phases[phase] = self._muted_phases.get(phase, 0) + 1
                exc_key = f"{phase}:{failure.get('exception') or 'unknown'}"
                self._muted_phase_exc[exc_key] = \
                    self._muted_phase_exc.get(exc_key, 0) + 1
                ms = failure.get("elapsed_ms")
                if isinstance(ms, (int, float)) and \
                        ms > self._muted_phase_max_ms.get(phase,
                                                          float("-inf")):
                    self._muted_phase_max_ms[phase] = ms
            else:
                self._muted_no_phase += 1
        self._latencies.append(seconds)

    def mark_retry(self):
        self.retried += 1

    def mark_recovered(self):
        self.recovered += 1

    def allows_second_retry(self, pause_s):
        """2e relance espacee : le budget se paie d'AVANCE.

        La telemetrie est l'objet du run (partage par la passe vivante, la
        passe d'archives et la seconde passe) : le budget est donc GLOBAL au
        run. Une pause qui ne tiendrait plus dedans est refusee — jamais un
        essai entame que le budget ne couvre pas."""
        budget = self._second_budget()
        if budget <= 0:
            return False
        return self._second_spent_s + pause_s < budget

    def _second_budget(self):
        if self.second_retry_budget is None:
            return STORE_SECOND_RETRY_BUDGET_S
        return self.second_retry_budget

    def mark_second_retry(self):
        self.second_retried += 1

    def charge_second_retry(self, seconds):
        """Pause + essai, tels que mesures : le budget se consomme au reel."""
        self._second_spent_s += max(0.0, seconds)

    def mark_second_recovered(self):
        self.second_recovered += 1

    def mark_second_skipped(self):
        """Refus de la 2e relance, motif distingue : desactivee (budget <= 0)
        ou budget epuise. `second_skipped` reste le total."""
        self.second_skipped += 1
        if self._second_budget() <= 0:
            self.second_disabled += 1
        else:
            self.second_exhausted += 1

    def _pct_ms(self, p):
        if not self._latencies:
            return None
        lats = sorted(self._latencies)
        idx = min(len(lats) - 1, int(round(p * (len(lats) - 1))))
        return round(lats[idx] * 1000.0, 1)

    def snapshot(self):
        """Dict machine-readable rendu tel quel dans le JSON de sortie."""
        lats = sorted(self._latencies)
        return {
            "calls": self.calls,
            "ok": self.calls - self.failed,
            "slow": sum(1 for x in lats if x >= self.slow_s),
            "failed": self.failed,
            "retried": self.retried,
            "recovered": self.recovered,
            # 2e relance espacee
            "second_retried": self.second_retried,
            "second_recovered": self.second_recovered,
            "second_skipped": self.second_skipped,
            "second_disabled": self.second_disabled,
            "second_exhausted": self.second_exhausted,
            "second_spent_s": round(self._second_spent_s, 1),
            "slow_threshold_s": self.slow_s,
            "p50_ms": self._pct_ms(0.50),
            "p95_ms": self._pct_ms(0.95),
            "max_ms": round(lats[-1] * 1000.0, 1) if lats else None,
            # #4729 recidive : phase(s) des lectures muettes
            "muted_by_phase": dict(self._muted_phases),
            "muted_exceptions": dict(self._muted_phase_exc),
            "muted_phase_max_ms": {k: round(v, 1)
                                   for k, v in self._muted_phase_max_ms.items()},
            "muted_no_phase": self._muted_no_phase,
        }

    def render(self):
        """Une ligne stderr, pour le run texte comme pour le run --json."""
        s = self.snapshot()
        line = (f"telemetrie lectures store : {s['calls']} appel(s), "
                f"{s['ok']} ok dont {s['slow']} lent(s) >= {self.slow_s:g} s, "
                f"{s['failed']} muet(s) ; relances {s['retried']} "
                f"({s['recovered']} recuperee(s)) ; p50 {s['p50_ms']} ms, "
                f"p95 {s['p95_ms']} ms, max {s['max_ms']} ms")
        if s["muted_by_phase"]:
            detail = ", ".join(f"{p}x{n}"
                               for p, n in sorted(s["muted_by_phase"].items()))
            line += f" ; muets par phase : {detail}"
        if s["second_retried"] or s["second_skipped"]:
            # Rendu seulement quand il y a quelque chose : la ligne d'un run
            # sans 2e relance reste byte-a-byte celle d'avant.
            skipped = []
            if s["second_exhausted"]:
                skipped.append(f"{s['second_exhausted']} budget epuise")
            if s["second_disabled"]:
                skipped.append(f"{s['second_disabled']} desactivee")
            skipped_txt = ", ".join(skipped) if skipped else "0 sans budget"
            line += (f" ; 2e relance {s['second_retried']} "
                     f"({s['second_recovered']} recuperee(s), "
                     f"{skipped_txt}, "
                     f"{s['second_spent_s']} s)")
        return line


class RunProgress:
    """Journal de PROGRESSION de l'organe (stderr).

    Mesure (03/12, siege po-2025, store PG reel) : la passe de store enchaîne
    ~1 lecture par dashboard ET par archive de condensation dans la fenetre de
    48 h — 870 appels en 900 s (1 `list`, 98 `read`, 771 `read_archive`),
    duree unitaire 0,6 a 1,2 s, maximum 5,5 s, AUCUN appel au-dela de la borne
    de 10 s. La passe est donc BORNEE appel par appel, mais sa duree totale est
    de plusieurs dizaines de minutes, et l'organe n'imprimait RIEN avant son
    verdict : un garde externe borne a 150 s voyait un « blocage » la ou il
    n'y avait qu'un silence, et le diagnostic envoyait vers un defaut
    inexistant (« appel dashboard sans borne interne »).

    Le journal rend la passe OBSERVABLE : un bandeau dit l'echelle et le
    plafond, une ligne par dashboard dit ou la passe en est. Il ne change
    NI le verdict NI le code de sortie — c'est une ligne de plus sur stderr.

    Desactive par `--no-progress` (les Cron qui captent stderr restent
    bavards sans le vouloir). Le singleton `PROGRESS` porte l'etat : le
    passer en parametre a travers `load_entries_from_store` aurait casse la
    signature d'appel du test d'injection (`_store_loader`).
    """

    PREFIX = "[organ]"

    def __init__(self):
        self.enabled = False
        self.t0 = time.monotonic()
        self.total_dashboards = 0
        self.current = 0
        self.archives_read = 0

    def reset(self, enabled=True):
        self.enabled = bool(enabled)
        self.t0 = time.monotonic()
        self.total_dashboards = 0
        self.current = 0
        self.archives_read = 0

    def elapsed(self):
        return time.monotonic() - self.t0

    def _emit(self, text):
        if self.enabled:
            print(f"{self.PREFIX} {text}", file=sys.stderr, flush=True)

    def banner(self, source, dashboards=None, archive_window_hours=None,
               archive_time_budget=None, archive_hard_ceiling=None):
        """Bandeau d'ouverture : l'echelle et le plafond de la passe."""
        if not self.enabled:
            return
        parts = [f"source={source}"]
        if dashboards is not None:
            parts.append(f"dashboards={dashboards}")
        if archive_window_hours:
            parts.append(f"fenetre_archives={archive_window_hours:g}h")
        if archive_time_budget:
            parts.append(f"budget_archives={archive_time_budget:g}s")
        if archive_hard_ceiling:
            parts.append(f"plafond={archive_hard_ceiling:g}s")
        parts.append("la passe est LONGUE (des dizaines de minutes) : "
                     "une borne externe sous le plafond tue une passe saine")
        self._emit("debut — " + " ; ".join(parts))

    def dashboards_found(self, count):
        self.total_dashboards = count
        self._emit(f"listing lu — {count} dashboard(s) a lire")

    def files_read(self, count):
        """Rejeu : les N fichiers DONNES sont les N dashboards de la passe.

        Le listing n'existe pas dans ce mode, donc `dashboards_found` n'est
        jamais appele et le resume imprimait « 0/0 dashboard(s) parcourus »
        sur un fichier sain — un bilan faux, pas seulement muet.
        """
        self.total_dashboards = count
        self.current = count
        self._emit(f"rejeu — {count} fichier(s) dashboard dans la passe")

    def dashboard_start(self, key, index, total):
        self.current = index
        self._emit(f"dashboard {index}/{total} {key} — "
                   f"{self.archives_read} archive(s) lue(s) a ce jour, "
                   f"{self.elapsed():.0f}s ecoulees")

    def archive_read(self):
        self.archives_read += 1

    def summary(self, extra=None):
        self._emit(f"fin — {self.current}/{self.total_dashboards} "
                   f"dashboard(s) parcourus, {self.archives_read} archive(s) "
                   f"lue(s), {self.elapsed():.0f}s"
                   + (f" ; {extra}" if extra else ""))


PROGRESS = RunProgress()


def load_entries_from_store(url, bearer, timeout=10.0, intercom_limit=200,
                            now=None, window_hours=None,
                            archive_window_hours=DEFAULT_ARCHIVE_WINDOW_HOURS,
                            archive_time_budget=DEFAULT_ARCHIVE_TIME_BUDGET_S,
                            archive_hard_ceiling=DEFAULT_ARCHIVE_HARD_CEILING_S,
                            telemetry=None):
    """Dashboards servis par le STORE (PG), meme transport que la sonnerie
    (review #4519 point c : les dashboards sont servis par PG ; le miroir G:
    gele apres le cut #4131 donnerait un faux « tout va bien » confiant).

    Rend (entries, errors, keys) — la meme signature que load_entries PLUS
    les cles lues (denominateur du rapport d'erreurs, #4643 : `paths`
    restait vide en source store et le message disait « sur 0 ») — ou None
    si le store est injoignable en entree (list illisible) : l'appelant
    decide alors du repli miroir, qui DEGRADE le verdict quand PG etait
    configure.

    Fenetre : les `intercom_limit` dernieres entrees PAR dashboard, et la
    couverture est VERIFIEE, pas supposee (review Hermes 04/11, reserve 1) :
    si `now` et `window_hours` sont donnes et que la plus ancienne entree lue
    d'un dashboard est PLUS RECENTE que le debut de fenetre, le dashboard
    rend une erreur — une escalade anterieure serait invisible, et le silence
    est exactement ce que l'organe existe pour rompre. Defaut 200 : mesure
    Hermes 04/11 (debits reels/nuit : CoursIA 12,85/h, cluster 7,25/h,
    roo-extensions 3,9/h) -> 200 entrees couvrent > 10 h partout ; la verif
    de couverture rend la constante auto-prouvee, pas crue sur parole.

    #4643 : la fenetre vivante ne suffit plus des qu'une condensation passe —
    elle retirait du vif un `[REPAIRED]` (sonnerie recurrente apres reparation
    documentee) ou l'escalade elle-meme (faux negatif). Chaque dashboard lit
    donc AUSSI ses archives de condensation creees dans
    `archive_window_hours` (defaut 48 h ; 0 desactive). Un listing d'archives
    illisible est une erreur d'instrument : « je ne vois pas les archives »
    est exactement l'angle mort, jamais un « aucune archive ». La symetrie de
    la fenetre etait le defaut (rouverte 14/11) : une escalade crossPostee
    survit plus longtemps que sa fermeture, qui sort de la fenetre avant elle.
    `second_pass_old_closures` relit donc les archives du workspace de la lane
    jusqu'a la date de pose de toute escalade encore ouverte et anterieure a
    la fenetre ; un budget epuise y est une erreur d'instrument (exit 1).

    #4661 -> #4951 : la passe d'archives est bornee par son TEMPS IMMOBILISE
    (`archive_time_budget`, defaut 900 s — couvre les 680 s de timeouts de la
    passe bloquee de #4661) et par un plafond mural de secours
    (`archive_hard_ceiling`, defaut 3600 s) ; 0/negatif desactive le plafond
    correspondant. Une lecture qui rend du contenu ne consomme RIEN : une
    passe saine et lente — 765 lectures, p50 1141 ms, 873 s mesurees sur un
    siege a proxy distant le 27/11 — ne saute plus aucune archive (#4951).
    Une lecture LOGIQUE compte pour UN : ses relances (#4643/#4729) et la
    2e relance espacee avec sa pause (#4958) font partie de sa duree.
    Le budget est GLOBAL a la passe, initialise au premier appel d'archive —
    les lectures vivantes ne le consomment pas. Au-dela, les archives
    restantes sont SAUTEES et la fenetre est declaree partiellement aveugle
    (erreur d'instrument, sortie 1 par le fail-closed) : mieux vaut une
    mesure partielle rendue en temps borne qu'un organe muet pendant 15
    minutes de lectures sequentielles (mesure motivante : 68 timeouts x 10 s
    sur un G: gele).

    #4643 (coques vides + timeouts clients) : une lecture d'archive MUETTE
    (transport None) est relancee UNE fois a timeout etendu — timeout client
    sporadique sur une archive saine (5 releves sur des fichiers de 32-39 Ko).
    Un rejet serveur isError ne se relance pas (deterministe, 7 ms mesures
    post-gel, c.6823202164) : son texte, rendu par le transport avec
    return_rejected_text, se classifie — signature coque sur une archive de
    la fenetre = lecture partielle #4796 (le vide ne prouve pas la coque
    depuis un siege : placeholder DriveFS), tout autre rejet = erreur
    d'instrument.

    #4729 : la relance muette est GENERALISEE a toutes les lectures (listing,
    vif, listings d'archives, fichiers d'archives, seconde passe) — sous
    charge flotte le chemin direct timeout sporadiquement, alors que le
    store repond (appends MCP de la meme fenetre). Chaque lecture est en
    plus MESUREE (ReadTelemetry) : l'appelant rend les chiffres, un exit 1
    sous charge se diagnostique sans rejouer la passe.

    2e relance ESPACEE (escalade web2-degraded-organ-20261125) : quand la
    relance unique reste MUETTE, un troisieme essai est pose apres une pause
    (`STORE_SECOND_RETRY_PAUSE_S`) — un appel = une session MCP neuve, donc
    un echec a travers essai ET relance designe la source, pas le client, et
    une panne de source d'une minute se rattrape en espaçant. Le tout est
    borne par `STORE_SECOND_RETRY_BUDGET_S` (global au run, pause + essai
    comptes au reel, 0/negatif = desactive) : au-dela, la lecture reste
    muette et `second_skipped` le dit. Le budget d'archives (#4661) reste le
    plafond dur ; ce budget-ci vit dessous.
    """
    call = _load_transport()
    tel = telemetry if telemetry is not None else ReadTelemetry()
    # #4951 : budget de la passe d'archives — temps immobile seulement. La
    # charge est posee ICI, au seul entonnoir de TOUTES les lectures : une
    # tentative `read_archive` qui n'a rien rendu (transport muet) consomme sa
    # duree reelle, une lecture qui rend du contenu ne consomme rien. Une
    # lecture LOGIQUE muette vaut donc essai + relance + pause + 2e relance
    # (#4958) : ce qui ne rend rien consomme sa duree reelle ENTIERE. La
    # seconde passe recoit `read_store` comme `call` et beneficie donc de la
    # meme mesure sans le savoir.
    archive_budget = ArchivePassBudget(archive_time_budget, archive_hard_ceiling)

    def _charge_archive_stall(action, elapsed, result):
        # Le chronometre mural part au PREMIER appel d'archive, qu'il reussisse
        # ou non ; le temps immobile ne compte que les tentatives sans contenu.
        if action != "read_archive":
            return
        archive_budget.start()
        if result is None:
            archive_budget.charge_stall(elapsed)

    # #4729 : TOUTES les lectures passent par la meme garde — mesure de
    # latence + relance UNE fois a timeout etendu sur echec MUET (transport
    # None). Signature celle du transport : la seconde passe recoit
    # `read_store` comme `call`, sans savoir qu'elle est gardee.
    def read_store(arguments, _url=None, _bearer=None, timeout_s=None,
                   return_rejected_text=False, **_ignored):
        action = arguments.get("action")
        first_s = timeout_s if timeout_s is not None else timeout
        call_telemetry = {}
        t0 = time.monotonic()
        result = call(arguments, url, bearer, timeout=first_s,
                      return_rejected_text=return_rejected_text,
                      telemetry=call_telemetry)
        elapsed = time.monotonic() - t0
        tel.observe(elapsed, result, call_telemetry)
        _charge_archive_stall(action, elapsed, result)
        if result is None:
            tel.mark_retry()
            call_telemetry = {}
            t0 = time.monotonic()
            result = call(arguments, url, bearer,
                          timeout=STORE_READ_RETRY_TIMEOUT_S,
                          return_rejected_text=return_rejected_text,
                          telemetry=call_telemetry)
            elapsed = time.monotonic() - t0
            tel.observe(elapsed, result, call_telemetry)
            _charge_archive_stall(action, elapsed, result)
            if result is not None:
                tel.mark_recovered()
            elif tel.allows_second_retry(STORE_SECOND_RETRY_PAUSE_S):
                # 2e relance ESPACEE : le defaut mesure survit a 10 s + 45 s
                # puis disparait (le meme fichier relu 3/3 en 213-240 ms a
                # +2 min) — on espace, on n'insiste pas.
                tel.mark_second_retry()
                t_second = time.monotonic()
                time.sleep(STORE_SECOND_RETRY_PAUSE_S)
                call_telemetry = {}
                t0 = time.monotonic()
                result = call(arguments, url, bearer,
                              timeout=STORE_SECOND_RETRY_TIMEOUT_S,
                              return_rejected_text=return_rejected_text,
                              telemetry=call_telemetry)
                tel.observe(time.monotonic() - t0, result, call_telemetry)
                second_elapsed = time.monotonic() - t_second
                tel.charge_second_retry(second_elapsed)
                # #4951 x #4958 : la 2e relance fait partie de la MEME lecture
                # logique — sa pause et son essai sont du temps immobile comme
                # les deux premiers essais. Sans cette charge, une lecture
                # muette de bout en bout immobilisait ~95 s muraux dont ~55 s
                # seulement comptes (mesure po-2024 sur l'arbre fusionne des
                # deux PR) : le budget ne mesurait plus la duree reelle.
                _charge_archive_stall(action, second_elapsed, result)
                if result is not None:
                    tel.mark_second_recovered()
            else:
                tel.mark_second_skipped()
        return result

    keys = store_keys_from_listing(read_store({"action": "list"}))
    if keys is None:
        return None
    PROGRESS.dashboards_found(len(keys))
    entries = []
    errors = []
    window_start = (now - timedelta(hours=window_hours)
                    if now is not None and window_hours else None)
    for dash_index, key in enumerate(keys, start=1):
        # Une ligne par dashboard, AU DEBUT de l'iteration : les `continue` du
        # corps (erreur de lecture, fenetre non couverte, budget epuise) ne
        # peuvent pas escamoter la ligne — c'est elle qui prouve que la passe
        # avance.
        PROGRESS.dashboard_start(key, dash_index, len(keys))
        result = read_store(read_arguments_for_key(key, intercom_limit))
        text = tool_result_text(result)
        if text is None:
            errors.append(f"{key}: lecture store sans contenu (relance incluse)")
            continue
        try:
            structured = entries_from_store_json(text)
        except ValueError as exc:
            # Enveloppe JSON mais entree inexploitable (horodatage absent ou
            # malforme) : on ne retombe PAS sur le parse markdown -- il lirait
            # du JSON comme du markdown et rendrait un dashboard « propre ».
            errors.append(f"{key}: enveloppe store inexploitable ({exc})")
            continue
        if structured is not None:
            dash_entries = structured
        else:
            suspicious = unrecognized_headers(text)
            if suspicious:
                # Review Hermes 04/11, reserve 2 : proche-match d'entete =
                # entree potentiellement invisible. Le dashboard reste lu
                # (act-then-degrade), mais la mesure ne peut pas rendre un 0/2
                # confiant.
                errors.append(f"{key}: {len(suspicious)} entete(s) proche(s) "
                              f"non reconnu(s) — entrees potentiellement "
                              f"invisibles (ex: {suspicious[0][:80]})")
            dash_entries = parse_entries(text)
        entries.extend(dash_entries)
        # Seule une lecture TRONQUEE peut cacher une entree anterieure : un
        # dashboard calme ou fraichement condense a moins de `intercom_limit`
        # entrees est entierement couvert (review ai-01 04/11 — la garde nue
        # sonnait sur du contenu normal).
        if (window_start is not None
                and len(dash_entries) >= intercom_limit):
            oldest = min(e["ts"] for e in dash_entries)
            if oldest > window_start:
                errors.append(
                    f"{key}: fenetre non couverte — plus ancienne entree lue "
                    f"{oldest.isoformat()} > debut de fenetre "
                    f"{window_start.isoformat()} (intercom_limit="
                    f"{intercom_limit}) ; une escalade anterieure serait "
                    f"invisible")
        # #4643 : le vif condense n'est qu'une PARTIE de la verite — les
        # archives recentes portent les declarations evacuees.
        # #4661 -> #4951 : la passe d'archives est BORNEE par son temps
        # immobile (et un plafond mural de secours). Le chronometre est pose
        # au PREMIER appel d'archive de la passe (pas a l'entree de la
        # fonction) : les lectures vivantes qui precedent ne le consomment
        # pas, et une execution sans archives ne construit aucun chronometre.
        if archive_window_hours:
            reason = archive_budget.check()
            if reason is not None:
                errors.append(
                    f"{key}: budget d'archives epuise ({reason}) — archives "
                    f"sautees ; la fenetre d'archives est PARTIELLEMENT "
                    f"AVEUGLE, un [REPAIRED] ou une escalade archivee serait "
                    f"invisible")
                continue
            listing = read_store(read_archive_arguments_for_key(key))
            names, listing_gap_note = archive_listing_after_pg_gap_retry(
                read_store, key, listing, url=url, bearer=bearer,
                timeout=timeout, budget=archive_budget)
            if names is None:
                errors.append(f"{key}: listing des archives illisible — la "
                              f"fenetre d'archives est AVEUGLE, un [REPAIRED] "
                              f"ou une escalade archivee serait invisible")
                continue
            if listing_gap_note is not None:
                # #4981 : symetrie listing de la lecture #5004 — les lots
                # servis par PG ne sont pas listes, la fenetre d'archives
                # est PARTIELLEMENT AVEUGLE : on lit ce qui est liste, mais
                # la passe se declare partielle.
                errors.append(
                    f"{key}: listing des archives a fenetre PG partielle "
                    f"({listing_gap_note}) — des lots servis par PG ne sont "
                    f"pas listes ; la fenetre d'archives est PARTIELLEMENT "
                    f"AVEUGLE, un [REPAIRED] ou une escalade archivee serait "
                    f"invisible ; mesure partielle")
            recent_archives = select_recent_archives(names, now,
                                                     archive_window_hours)
            for index, name in enumerate(recent_archives):
                reason = archive_budget.check()
                if reason is not None:
                    skipped = len(recent_archives) - index
                    errors.append(
                        f"{key}: budget d'archives epuise ({reason}) — "
                        f"{skipped} archive(s) restante(s) sautee(s) ; la "
                        f"fenetre d'archives est PARTIELLEMENT AVEUGLE, un "
                        f"[REPAIRED] ou une escalade archivee serait invisible")
                    break
                # #4643 -> #4729 : la relance muette vit dans read_store —
                # meme contrat (UNE relance a timeout etendu sur None, un
                # rejet serveur isError ne se relance pas : deterministe,
                # 7 ms mesures post-gel, c.6823202164).
                archive_result = read_store(
                    read_archive_arguments_for_key(key, archive_file=name),
                    return_rejected_text=True)
                rejected = archive_rejected_text(archive_result)
                if rejected is not None:
                    # #4643 : rejet serveur isError, texte rendu par le
                    # transport (opt-in). Tout rejet autre que la signature
                    # coque = erreur d'instrument.
                    # #4796 : la signature « frontmatter manquant » sur une
                    # archive de la FENETRE n'est plus un WARN — depuis un
                    # siege, le vide ne prouve pas la coque (placeholder
                    # DriveFS encore vide, mesure po-2024 16/11) : lecture
                    # partielle, comme un dashboard illisible.
                    if ARCHIVE_HUSK_SIGNATURE in rejected.lower():
                        errors.append(archive_window_husk_error(key, name,
                                                                rejected))
                    else:
                        errors.append(f"{key}/{name}: rejet serveur "
                                      f"({rejected[:120]})")
                    continue
                archive_text = tool_result_text(archive_result)
                if archive_text is None:
                    errors.append(f"{key}/{name}: lecture archive sans "
                                  f"contenu (relance incluse)")
                    continue
                # #4981 : « introuvable » + fenetre PG partielle = PG muet sur
                # cette lecture, pas un lot absent — une relance bornee avant
                # de classer (note rentree dans le libelle).
                archive_text, pg_gap_retry = archive_text_after_pg_gap_retry(
                    read_store, key, name, archive_text, url, bearer,
                    timeout=timeout, budget=archive_budget)
                PROGRESS.archive_read()
                try:
                    structured = entries_from_archive_json(archive_text)
                except ValueError as exc:
                    lowered = str(exc).lower()
                    if ARCHIVE_UNREADABLE_SIGNATURE in lowered:
                        # #4981 : fichier present, contenu non servi par le
                        # client de synchronisation du serveur — pas une
                        # absence. Meme verdict (lecture partielle).
                        errors.append(archive_window_unreadable_error(
                            key, name, str(exc)))
                    elif archive_pg_gap_is_transient(exc):
                        # #4981 (web1) : PG s'est tu sur cette lecture —
                        # l'absence n'est PAS etablie. Relance bornee deja
                        # tentee ; meme verdict, libelle exact.
                        errors.append(archive_window_pg_gap_error(
                            key, name, str(exc), pg_gap_retry))
                    elif ARCHIVE_ABSENT_SIGNATURE in lowered:
                        # c.458 : nom listé, fichier absent du miroir de ce
                        # siege — le transport a repondu et a nomme le motif.
                        # Lecture partielle (exit 1), diagnostics distincts.
                        errors.append(archive_window_absent_error(key, name,
                                                                  str(exc)))
                    elif ARCHIVE_HUSK_SIGNATURE in lowered:
                        # #4643 -> #4796, couche JSON : une enveloppe en
                        # echec portant la signature husk garde le meme
                        # traitement que la couche transport — dans la
                        # fenetre, lecture partielle, pas un WARN.
                        errors.append(archive_window_husk_error(key, name,
                                                                str(exc)))
                    else:
                        errors.append(f"{key}/{name}: enveloppe archive "
                                      f"inexploitable ({exc})")
                    continue
                # #5002 : provenance de chaque entree lue — de quelle archive
                # elle vient, et quand cette archive a ete creee. L'organe est
                # sans etat : le jour ou cette archive sort de la fenetre, la
                # declaration qu'elle porte cesse d'etre lue sans qu'aucune
                # sortie ne le dise. Datee ici, la sortie se CALCULE.
                stamp = archive_name_stamp(name)
                for entry in structured:
                    entry["archive"] = name
                    entry["archive_at"] = stamp
                entries.extend(structured)
    # #4643 (rouverte 14/11) : la fenetre d'archives est SYMETRIQUE, et c'est
    # le defaut — une escalade crossPostee survit plus longtemps que sa
    # fermeture, postee sur le seul dashboard de sa lane. Pour une escalade
    # encore ouverte et posee AVANT la coupure d'archives, une seconde passe
    # relit les archives du workspace de sa lane jusqu'a sa date de pose (meme
    # budget #4661). `now` absent = aucune datation possible : pas de passe.
    archive_cutoff = (now - timedelta(hours=archive_window_hours)
                      if now is not None and archive_window_hours else None)
    if archive_cutoff is not None:
        extra_closures, pass_errors = second_pass_old_closures(
            entries, keys, archive_cutoff, read_store, url, bearer, timeout,
            archive_budget)
        entries.extend(extra_closures)
        errors.extend(pass_errors)
    return entries, errors, keys


def mirror_is_stale(entries, now, cycle_hours=DEFAULT_CYCLE_HOURS):
    """Vrai si la plus recente entree lue depasse un cycle (review #4519
    point c, plancher alternatif) : un miroir gele n'est pas une erreur de
    lecture, c'est pire — il repond un faux « rien a signaler » sur des
    donnees mortes. Un ensemble sans AUCUNE entree est stale par construction.
    """
    if not entries:
        return True
    newest = max(entry["ts"] for entry in entries)
    return now - newest > timedelta(hours=cycle_hours)


def strip_declaration_tokens(text):
    """Remplace tout token de declaration par son mot (review #4519 point b).

    Applique au texte de la sonnerie : un `[REPAIRED]` ou `[DEGRADED]` litteral
    dans le post de sonnerie serait lu par le prochain run comme la reparation
    de l'escalade qu'il sonne -- la sonnerie fermerait sa propre alarme.
    """
    # Le token est rendu adosse, pas traduit : « un `REPAIRED` de la lane »
    # reste lisible et ne peut pas deriver en « un reparation » (accord casse,
    # NIT review ai-01 04/11) — le mot est un token anglais, pas un nom francais.
    return DECLARATION_TOKEN_RE.sub(lambda m: f"`{m.group(1)}`", text)


# #5041 (decision user 01/12/2026, option (a)) : le dashboard decoupe tout
# `append` dont le contenu depasse 4 Kio en parties `**[PART n/N]**`
# (dashboard.ts, MAX_INDIVIDUAL_MESSAGE_BYTES). Une sonnerie a UNE ligne par
# ESCALADE franchissait ce seuil des la trentaine d'echeances : 11 parties
# taggees ASK-USER sur `global` pour la seule sonnerie du 30/11 14:10Z (releve
# de l'issue), qui noyaient les vraies questions du user. La sonnerie tient
# sous le seuil : une ligne par LANE reparable (toutes nommees, l'extrait en
# plus tant que la taille le permet), le range-a-part en comptes par classe.
RING_MAX_BYTES = 4096


def _utf8_len(text):
    """La taille que le dashboard mesure : des OCTETS UTF-8, pas des
    caracteres (un tiret cadratin ou un accent en compte trois)."""
    return len(text.encode("utf-8"))


def ring_lane_groups(items):
    """Une entree par LANE, la plus ancienne escalade d'abord (#5041).

    Rend [(lane, count, item)] : `item` est l'escalade la plus ancienne de la
    lane (la premiere posee) -- son echeance et son extrait representent le
    groupe. Une lane qui re-escalade quinze fois n'occupe qu'une ligne.
    """
    groups = {}
    for item in items:
        group = groups.get(item["lane"])
        if group is None:
            groups[item["lane"]] = [1, item]
        else:
            group[0] += 1
            if item["posted"] < group[1]["posted"]:
                group[1] = item
    return sorted(((lane, count, item)
                   for lane, (count, item) in groups.items()),
                  key=lambda group: (group[2]["posted"], group[0]))


_RING_MINUTE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")


def _ring_minute(text):
    """L'instant de la sonnerie, a la MINUTE.

    La seconde et la microseconde n'y disent rien au lecteur et coutent dix
    octets par date : le lot reel du 01/12 (26 lanes reparables) tient sous le
    seuil a la minute, et laissait trois lanes de cote a la microseconde. Une
    valeur qui n'est pas un instant ISO reste telle quelle ; le fuseau, s'il
    est ecrit, est garde.
    """
    text = str(text)
    match = _RING_MINUTE_RE.match(text)
    if match is None:
        return text
    return text[:16] + (match.group(1) or "")


def ring_lane_line(lane, count, item, detailed=True):
    """La ligne d'une lane reparable, avec ou sans son extrait.

    Une lane a UNE escalade se lit comme avant #5041, les instants a la
    minute pres : la deduplication #4896 ne relit que la lane
    (`- <lane> — ...`).
    """
    posted, deadline = _ring_minute(item["posted"]), _ring_minute(item["deadline"])
    if count == 1:
        line = (f"- {lane} — degrade depuis {posted}, "
                f"echeance {deadline} depassee")
    else:
        line = (f"- {lane} — {count} escalade(s), la plus ancienne degrade "
                f"depuis {posted}, echeance {deadline} "
                f"depassee")
    if detailed:
        line += f" : {item['excerpt'][:120]}"
    return strip_declaration_tokens(line)


def ring_apart_counts(host):
    """`#3345 x33` par defaut connu de l'hote (#5041) : le compte PAR CLASSE."""
    per_ref = {}
    for item in host:
        ref = item.get("known_defect") or "sans reference"
        per_ref[ref] = per_ref.get(ref, 0) + 1
    return ", ".join(f"{ref} x{count}" for ref, count in sorted(per_ref.items()))


RING_APART_HEADLINE = ("[ASK-USER][DEGRADED-ESCALATION] aucune panne reparable en "
                       "retard ; ")


def ring_apart_headline(host, reader):
    """L'en-tete d'un lot SANS panne reparable (#4730) : le compte par classe,
    et rien d'autre (#5041). Le remede du lecteur reste nomme (#4729).

    Ce texte est aussi la MARQUE que la deduplication relit dans les sonneries
    de la tranche (`summary_ring_already_posted`) : le lot n'y publie aucune
    lane, sa sonnerie se reconnait a son en-tete.
    """
    host_count = f"{len(host)} defaut connu de l'hote"
    if host:
        host_count += f" : {ring_apart_counts(host)}"
    headline = (f"{RING_APART_HEADLINE}{len(host) + len(reader)} "
                f"escalade(s) rangee(s) a part ({host_count}, "
                f"{len(reader)} panne du lecteur)")
    if reader:
        # Sans section dediee, le remede reste dans l'en-tete.
        headline += (f" ; remede siege du lecteur : variable "
                     f"ORGAN_ENV_FILE (chemin) ou --env-file")
    return headline + "."


def _ring_overflow_line(count):
    # Vrai dans les deux cas de debord : une lane jamais sonnee dans la
    # tranche est nommee a la sonnerie suivante ; une lane deja sonnee (passee
    # en fin de liste, #4896) l'a ete par la precedente.
    return (f"... et {count} lane(s) de plus, non listee(s) : le message "
            f"atteindrait la taille a partir de laquelle le dashboard le "
            f"decoupe. Leur echeance reste due ; nommees par la sonnerie "
            f"precedente de la tranche, ou par la suivante. Liste complete : "
            f"la sortie de l'organe.")


def _ring_notice_overflow_line(count):
    return (f"... et {count} avis de sortie de fenetre de plus, non listes : "
            f"la taille du message l'empeche. Liste complete : la sortie de "
            f"l'organe.")


RING_NOTICE_SHARE = 2  # les avis ont au plus 1/2 du message


def _ring_fit_notices(head, notices, tail, max_bytes):
    """(avis emis, avis non listes) sous `max_bytes`, dans l'ordre donne (du
    plus proche de sortir au plus lointain) : on s'arrete au premier qui ne
    tient plus -- les suivants ne seraient pas plus urgents.

    Le bloc des avis n'a jamais plus de `max_bytes // RING_NOTICE_SHARE` :
    sinon une masse d'avis evincerait toutes les lanes reparables, le corps ne
    nommerait aucune lane, et la deduplication (#4896) lirait la lane auteur a
    leur place -- le lot re-sonnerait a chaque passage de la tranche.
    """
    def size(lines):
        return _utf8_len("\n".join(head + lines + tail))

    share, used, emitted = max_bytes // RING_NOTICE_SHARE, 0, []
    for line in notices:
        weight = _utf8_len(line) + 1
        if used + weight > share or size(emitted + [line]) > max_bytes:
            break
        used += weight
        emitted.append(line)
    return emitted, len(notices) - len(emitted)


def _ring_fit_lines(head, lane_lines, tail, max_bytes):
    """(lignes de lanes emises, lanes non listees) sous `max_bytes`.

    Chaque lane entre d'abord sous sa forme COMPACTE : toutes les lanes sont
    nommees avant qu'aucune n'ait son extrait. Le budget restant sert ensuite
    l'extrait, de la plus ancienne a la plus recente. Une lane qui ne tient
    meme pas compacte n'est pas listee : elle est comptee, jamais oubliee --
    l'appelant l'annonce, et la deduplication la fera sonner au passage
    suivant (elle ne figure dans aucune sonnerie de la tranche).
    """
    def size(lines):
        return _utf8_len("\n".join(head + lines + tail))

    emitted, selected, dropped = [], [], 0
    for compact, detailed in lane_lines:
        if size(emitted + [compact]) <= max_bytes:
            emitted.append(compact)
            selected.append(detailed)
        else:
            dropped += 1
    for index, detailed in enumerate(selected):
        candidate = list(emitted)
        candidate[index] = detailed
        if size(candidate) <= max_bytes:
            emitted = candidate
    return emitted, dropped


def _author_lane(author):
    """(lane `machine:workspace`, machine) d'un auteur de sonnerie.

    `author` est la forme de `ring_author()` (`{"machineId", "workspace"}`) ;
    une chaine est acceptee telle quelle (machine = lane).
    """
    if isinstance(author, dict):
        machine = str(author.get("machineId") or "")
        workspace = str(author.get("workspace") or "")
        return (f"{machine}:{workspace}" if workspace else machine), machine
    text = str(author or "")
    return text, text


def ring_rung_by_line(author):
    """#5041 (suite) : qui a sonne, quand l'hote a refuse de l'estampiller.

    Le champ `author` a ete refuse par `assertStampsMachine` (#4135) et la
    sonnerie est repartie SANS lui : le dashboard l'a donc estampillee de
    l'hote qui sert l'appel. Le corps garde la lane qui sonne et nomme le
    remede -- une entree MACHINE entiere (sans `:workspace` : une entree de
    lane reste inerte sur ce garde) dans `ROOSYNC_TRUSTED_CALLER_IDS` du
    process RSM qui sert.

    La ligne ne commence pas par `- <lane> — ` : `ring_lanes_from_body` ne
    doit pas la lire comme une lane du lot (#4896).
    """
    lane, machine = _author_lane(author)
    return (f"Sonnee par {lane} ; l'hote a refuse d'estampiller cet auteur, "
            f"la sonnerie porte donc son identite. Remede : entree machine "
            f"`{machine}` dans ROOSYNC_TRUSTED_CALLER_IDS du process RSM.")


def build_ring_content(overdue, window_notices=None, max_bytes=None,
                       rung_lanes=None, rung_by=None):
    """Le corps de la sonnerie, sous le seuil de decoupage du dashboard (#5041).

    Resume + escalades REPARABLES, une ligne par lane. Le range a part
    (#4730 defaut connu de l'hote, #4729 panne du lecteur) n'a jamais de
    ligne : un compte par classe dans l'en-tete, le detail restant sur la
    sortie de l'organe. Le message tient sous `max_bytes` : ce qui ne tient
    pas est compte sur une ligne de debord, jamais coupe par le dashboard.

    `rung_by` (#5041, suite) : la lane qui sonne quand l'hote a refuse son
    estampille d'auteur -- nommee en pied de message (`ring_rung_by_line`),
    dans le budget comme le pied.

    Ordre de priorite quand la taille serre -- ce qui ne reviendra pas part
    d'abord :
      1. les avis de sortie de fenetre #5002 (verbatim : l'organe ne lira
         plus l'escalade une fois sortie) -- au plus la moitie du message,
         le reste compte sur une ligne de debord ; seuls les avis des
         escalades reparables lui sont passes (#5041) ;
      2. les lanes reparables, toutes nommees en compact avant qu'aucune
         n'ait son extrait -- les instants a la minute (`_ring_minute`) : a
         la microseconde, le lot du 01/12 laissait trois lanes au debord ;
      3. les extraits, de la plus ancienne escalade a la plus recente.

    Deux regles que la taille ne commande pas :
      - `rung_lanes` (deja sonnees dans la tranche, #4896) sont listees en
        dernier : au debord, ce sont elles qui tombent, jamais une lane dont
        c'est la premiere sonnerie de la tranche ;
      - un lot SANS panne reparable n'a que l'en-tete du lot
        (`ring_apart_headline`) : aucune lane du range a part n'y est nommee.
        Sa deduplication ne se lit donc pas dans les lanes du corps, mais
        dans la presence de cette en-tete parmi les sonneries de la tranche
        (`summary_ring_already_posted`).
    """
    max_bytes = max_bytes or RING_MAX_BYTES
    # #4730 : un defaut connu de l'hote reste une escalade due, mais aucune
    # lane ne peut le reparer : il est range A PART, apres les pannes
    # reparables, pour ne pas noyer celles-ci.
    # #4729 : la panne du LECTEUR de l'organe (exit 1) est rangie a part
    # aussi -- ouverte et visible, mais hors du compteur de dette de
    # service ; un defaut d'hote prime sur la mention lecteur.
    repairable = [i for i in overdue
                  if not i.get("known_defect") and not i.get("reader_defect")]
    host = [i for i in overdue if i.get("known_defect")]
    reader = [i for i in overdue
              if i.get("reader_defect") and not i.get("known_defect")]
    # #4729 : le remede est nomme -- la lane concernee peut reparer son
    # lecteur elle-meme (GO c.7032224803). #4901 : la forme durable est le
    # pointeur de siege, --env-file reste la forme d'un appel seul.
    reader_clause = (f"{len(reader)} rangee(s) a part : panne du "
                     f"lecteur de l'organe (exit 1), remede siege : "
                     f"variable ORGAN_ENV_FILE (chemin) ou --env-file")
    if repairable:
        headline = (f"[ASK-USER][DEGRADED-ESCALATION] {len(repairable)} "
                    f"escalade(s) d'environnement degrade non reparee(s) dans "
                    f"les delais, sur {len(ring_lane_groups(repairable))} "
                    f"lane(s)")
        if host:
            headline += (f" ; {len(host)} autre(s) rangee(s) a part : defaut "
                         f"connu de l'hote ({ring_apart_counts(host)}), "
                         f"qu'aucune lane ne peut reparer")
        if reader:
            headline += f" ; {reader_clause}"
        lines = [headline + "."]
    else:
        lines = [ring_apart_headline(host, reader)]
    lines.append("Liste complete, extrait par extrait : la sortie de l'organe "
                 "(pas ce message).")

    # #5002 : l'avis de sortie de fenetre voyage AVEC la sonnerie — le
    # stderr de la lane qui lance l'organe ne touche que cette lane ; le
    # dashboard global est lu par toutes les lanes a chaque cycle. Le texte
    # passe par `strip_declaration_tokens` : un `[REPAIRED]` litteral dans la
    # sonnerie serait lu comme la reparation de l'escalade qu'elle sonne.
    notices = [strip_declaration_tokens(f"- {notice}")
               for notice in window_notices or []]
    rung = rung_lanes or ()
    # Trier sur le seul rang deja-sonnee / pas encore : l'ordre d'origine
    # (la plus ancienne d'abord) est conserve dans chaque rang (tri stable).
    # Un lot sans panne reparable n'a AUCUNE ligne de lane.
    lane_lines = [(lane, ring_lane_line(lane, count, item, detailed=False),
                   ring_lane_line(lane, count, item))
                  for lane, count, item in ring_lane_groups(repairable)]
    lane_lines.sort(key=lambda entry: entry[0] in rung)

    # Ce qui est PERISSABLE part d'abord. Un avis d'escalade qui sort de la
    # fenetre ne reviendra pas (l'organe ne la lira plus) ; une escalade due
    # est re-sonnee au passage suivant. Au debord chacun est COMPTE, jamais
    # oublie : la ligne qui le dit est reservee pendant l'ajustement (son
    # nombre a au plus autant de chiffres que celui du lot) -- et seulement
    # alors : un ajustement SANS reserve qui fait tout tenir est le bon, une
    # reserve inutile priverait le message de deux ou trois lanes.
    footer = ["Le mecanisme porte l'echeance, pas la memoire de la lane : "
              "un `REPAIRED` de la lane ferme l'escalade ; un bilan de "
              "cycle ne ferme rien."]
    if rung_by:
        footer.append(ring_rung_by_line(rung_by))
    lane_overflow = _ring_overflow_line(len(lane_lines))
    if notices:
        lines.append("Escalades qui sortent de la fenetre de lecture de "
                     "l'organe (annonce #5002) — sans re-post ni `REPAIRED` de "
                     "la lane, l'organe ne les lira plus ni ne les sonnera plus :")
        emitted, dropped = _ring_fit_notices(lines, notices,
                                              [lane_overflow] + footer,
                                              max_bytes)
        if dropped:
            emitted, dropped = _ring_fit_notices(
                lines, notices,
                [_ring_notice_overflow_line(len(notices)), lane_overflow]
                + footer, max_bytes)
        lines.extend(emitted)
        if dropped:
            lines.append(_ring_notice_overflow_line(dropped))
    pairs = [(compact, detailed) for _lane, compact, detailed in lane_lines]
    emitted, dropped = _ring_fit_lines(lines, pairs, footer, max_bytes)
    if dropped:
        emitted, dropped = _ring_fit_lines(lines, pairs,
                                           [lane_overflow] + footer,
                                           max_bytes)
    lines.extend(emitted)
    if dropped:
        lines.append(_ring_overflow_line(dropped))
    lines.extend(footer)
    return "\n".join(lines)


def build_ring_id(overdue, now=None, seen_ring_entries=None):
    """Cle d'idempotence (#3276) + decision de sonnerie (#4896, option b).

    Rend l'id a poster, ou `None` : ne RIEN sonner.

    Tranche : meme lot, meme jour -> meme id (une sonnerie par jour, pas par
    tick) ; le lendemain la tranche change -> re-sonne. La cle ne porte PAS
    l'hote et le lot est trie avant l'empreinte : deux sieges qui mesurent le
    meme etat calculent la meme decision (#4677), et l'append du dashboard
    ignore un id deja present.

    #4730/#4729 : l'empreinte porte le lot REPARABLE des qu'il y en a un —
    un defaut d'hote ou une panne de lecteur qui s'ajoute ne re-sonne pas le
    jour ou la dette de service n'a pas bouge.

    #4896 (decision (b), nouveaute jugee PAR LANE) : quand
    `seen_ring_entries` est fourni (les entrees deja lues, dont le dashboard
    `global`), le lot sonne est filtre aux lanes ABSENTES de toutes les
    sonneries de la tranche courante. Une lane qui re-escalade dans la
    tranche ne sonne pas (elle a deja ete sonnee) ; une lane NEUVE sonne ;
    un lot qui RETRECIT ne sonne pas (sa seule lane reste dans les sonneries
    vues -> lot vide -> `None`). Le lendemain, la tranche change et tout ce
    qui reste echu re-sonne (les sonneries de la veille sont hors tranche).
    Un lot SANS panne reparable (#5041) ne passe pas par ce filtre : il se
    decide sur le seul `summary_ring_already_posted`. Son empreinte est une
    constante -- les lanes du lot n'y entrent pas, une lane du lot deja
    sonnee dans la tranche (pour une panne reparable, depuis reparee)
    n'eteint pas un resume qui n'a pas ete poste.

    `seen_ring_entries=None` (auto-appels internes, selftest) garde le
    comportement d'origine : empreinte du lot entier, toujours une sonnerie
    sur un exit 2.
    """
    now = now or time.time()
    # #4729 : la panne du lecteur est exclue du lot comme le defaut d'hote.
    repairable = [i for i in overdue
                  if not i.get("known_defect") and not i.get("reader_defect")]
    lot = repairable or overdue
    if seen_ring_entries is not None:
        if not repairable:
            # #5069 : un lot sans panne reparable se decide sur le seul resume
            # deja poste. Son empreinte est une constante ("apart-summary") :
            # les lanes du lot n'y entrent pas. Le filtre par lane n'avait
            # rien a y filtrer, et pouvait pourtant vider le lot -- une lane
            # sonnee plus tot dans la tranche pour une panne reparable
            # (depuis reparee) garde une escalade rangee a part -- et eteindre
            # un resume qui n'avait jamais ete poste.
            if summary_ring_already_posted(seen_ring_entries, now):
                return None
        else:
            already = ring_lanes_already_posted(seen_ring_entries, now=now)
            lot = [i for i in lot if i["lane"] not in already]
            if not lot:
                return None  # decision (b) : lot retreci / lane deja sonnee
    # Un seul identifiant par tranche pour les resumes, meme si deux sieges
    # lisent des lots partiels differents avant de voir la premiere sonnerie.
    payload = ("|".join(sorted(f"{i['lane']}:{i['posted']}" for i in lot))
               if repairable else "apart-summary")
    digest = hashlib.md5(payload.encode("utf-8")).hexdigest()[:12]
    return f"degraded-escalation-{digest}-{int(now // 86400)}"


def summary_ring_already_posted(entries, now):
    """Un résumé sans panne réparable a déjà été sonné dans la tranche UTC.

    Reconnu a l'EN-TETE du corps, lu par `declaration_text` : le miroir
    serialise `[msg: id]` et `[tags: ...]` AVANT le corps. Un resume de
    l'ancienne forme (avant #5041) porte la meme en-tete et compte aussi.
    """
    slice_start = int(now // 86400) * 86400
    for entry in entries:
        identifier = entry.get("id") or ""
        if not (identifier.startswith("degraded-escalation-")
                or RING_TAG in (entry.get("tags") or set())):
            continue
        timestamp = entry["ts"].timestamp()
        if slice_start <= timestamp < slice_start + 86400 and declaration_text(entry.get("body") or "").startswith(RING_APART_HEADLINE):
            return True
    return False


def ring_lanes_already_posted(entries, now=None):
    """Lanes deja sonnees dans la tranche de 24 h courante (#4896).

    Parcourt les entrees DEJA LUES (le dashboard `global` fait partie du
    store et du miroir — aucune lecture supplementaire) et rend l'ensemble
    des lanes ciblees par une sonnerie de la tranche courante de `now`.
    Une entree est une sonnerie si son id porte la forme
    `degraded-escalation-` OU si elle porte le tag RING_TAG : l'id est le
    marqueur principal, le tag rattrape une sonnerie dont l'id serait
    illisible — sinon elle re-sonnerait ses lanes.

    Les lanes ciblees sont lues dans le CORPS : une sonnerie est postee par
    UNE lane mais EN LISTE toutes les lanes du lot ; seul le corps les porte.
    Repli sur la lane AUTEUR si le corps n'en liste aucune (forme inconnue) :
    ne jamais sous-compter une sonnerie vue. Un resume sans panne reparable
    (#5041) est reconnu a son en-tete et ne compte pour aucune lane -- il est
    decide par `summary_ring_already_posted`, jamais par ce repli.

    La fonction est PURE et deux sieges qui ont lu le meme etat en rendent
    le meme ensemble : la decision qui la consomme reste inter-sieges
    (#4677), aucun hote n'y entre.
    """
    now = now or time.time()
    slice_start = int(now // 86400) * 86400
    posted = set()
    for entry in entries:
        identifier = entry.get("id") or ""
        is_ring = identifier.startswith("degraded-escalation-") \
            or RING_TAG in (entry.get("tags") or set())
        if not is_ring:
            continue
        if not slice_start <= entry["ts"].timestamp() < slice_start + 86400:
            continue  # hors de la tranche UTC courante
        body = declaration_text(entry.get("body") or "")
        if body.startswith(RING_APART_HEADLINE):
            continue  # un résumé ne sonne aucune lane réparable
        lanes = ring_lanes_from_body(body)
        if lanes:
            posted.update(lanes)
        elif entry.get("lane"):
            posted.add(entry["lane"])
    return posted


_RING_LANE_LINE_RE = re.compile(r"^- ([^\s]+) — ")
# En-tete de section du range a part dans les sonneries d'AVANT #5041.
_RING_APART_SECTION_RE = re.compile(r"^Rangees a part -- ")


def ring_lanes_from_body(body):
    """Lanes listees dans le corps d'une sonnerie, dans l'ordre, dedoublonnees.

    Une ligne `- <lane> — ...` identifie une lane sonnee. Le resume sans panne
    reparable ne nomme aucune lane. Les sonneries d'AVANT #5041 nommaient le
    range a part apres un en-tete de section (`Rangees a part -- ...`) : ces
    lanes ne comptent pas, une escalade reparable qui survient ensuite sur
    l'une d'elles sonne.
    """
    lanes = []
    for line in body.splitlines():
        if _RING_APART_SECTION_RE.match(line):
            break  # ancienne forme : tout ce qui suit est range a part
        match = _RING_LANE_LINE_RE.match(line)
        if match and match.group(1) not in lanes:
            lanes.append(match.group(1))
    return lanes


def _load_transport():
    """call_dashboard_tool() depuis detect-approval-stalls.py — un seul
    transport de dashboard pour la flotte, pour LIRE le store comme pour
    POSTER la sonnerie (review #4519 point c : la lecture prend le meme
    chemin que l'ecriture, jamais un second client). Meme motif que
    check-mcp-seats.py qui importe handshake(). Importlib : le nom de fichier
    porte un tiret, il n'est pas importable comme module."""
    return _stalls_module().call_dashboard_tool


@lru_cache(maxsize=1)
def _stalls_module():
    """detect-approval-stalls.py charge comme module (importlib : le nom du
    fichier porte un tiret)."""
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location(
        "detect_approval_stalls", here / "detect-approval-stalls.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def parse_ring_author(value):
    """`machine:workspace` (ou `machine|workspace`) explicite -> auteur.

    Rend `{"machineId", "workspace"}` ou `None` si la valeur est vide ou n'a
    pas la forme machine:workspace. Machine en minuscules (comme les lanes des
    dashboards) ; workspace garde tel quel (un espace = chemin est normalise
    par le serveur a l'ecriture, ms#2491).
    """
    text = str(value or "").strip()
    if not text:
        return None
    if "|" in text:
        machine, workspace = text.split("|", 1)
    elif ":" in text:
        machine, workspace = text.split(":", 1)
    else:
        return None
    machine = machine.strip().lower()
    workspace = workspace.strip()
    if not machine or not workspace:
        return None
    return {"machineId": machine, "workspace": workspace}


def ring_author(author=None, lane=None):
    """La lane qui signe la sonnerie, prise dans un ARGUMENT EXPLICITE (#5232 seat-pass).

    `--author machine:workspace` d'abord, sinon la valeur de `--lane
    machine:workspace` (le passage filtre est la lane qui sonne) : la lane qui
    a fait la passe signe sa propre sonnerie. JAMAIS deduite du repertoire
    courant -- jusqu'au 29/12 ring_author() lisait `os.getcwd()` et une passe
    de la lane Maintenance d'ai-01 a ete estampillee `myia-ai-01|roo-extensions`
    (mesure du 28/12 00:17Z). Sans argument explicite, rend `None` : la
    sonnerie part sous l'estampille par defaut de l'hote et l'organe le DIT.
    """
    return parse_ring_author(author) or parse_ring_author(lane)


# #4672 : le fichier d'environnement deploye par le lanceur compagnon
# (run-approval-stall-detector.ps1 / install-approval-stall-detector-task.ps1
# -BotEnvFile). L'organe le lit lui-meme : la commande canonique ne doit
# exiger aucun sourcing manuel du bearer.
ORGAN_ENV_FILE = Path.home() / ".roo-state-manager" / "stall-detector.env"

# #4901 : pointeur de siege. La variable ORGAN_ENV_FILE porte UNIQUEMENT le
# chemin du fichier CLE=valeur deja present sur le siege (aucun secret n'est
# copie : le bearer reste dans son fichier unique). Sans elle, un siege dont
# le lanceur ne depose pas stall-detector.env et dont l'environnement de
# session ne porte pas le bearer sort en 1 a CHAQUE appel sans drapeau.
# Une session OUVERTE avant la pose du pointeur (instance VS Code demarree
# avant le setx) n'a pas la variable dans son environnement de processus :
# le repli lecture-seule de HKCU\Environment la retrouve sans redemarrage.
ORGAN_ENV_POINTER = "ORGAN_ENV_FILE"

# Seules ces cles sont lues : un fichier d'environnement peut porter bien
# d'autres secrets, l'organe ne materialise jamais les valeurs inutilisees.
_ORGAN_ENV_KEYS = ("MCP_PROXY_BEARER", "MCP_PROXY_BASE_URL", "MCP_PROXY_URL")


def read_hkcu_env_pointer():
    """Relecture LECTURE SEULE du pointeur de siege dans `HKCU\\Environment`.

    #4901 : une session ouverte avant la pose du pointeur (ex. instance VS
    Code demarree avant le setx) n'a pas ORGAN_ENV_FILE dans son
    environnement de processus, alors que le registre porte deja le CHEMIN.
    Ne lit QUE cette variable — aucune autre valeur n'est materialisee, et
    rien n'est jamais ecrit (acces `KEY_READ` uniquement). Non-Windows, cle
    absente, valeur absente/vide, lecture en echec : `None` — repli silencieux
    sur l'etache suivante de la precedence.
    """
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0,
                             winreg.KEY_READ) as key:
            value, _regtype = winreg.QueryValueEx(key, ORGAN_ENV_POINTER)
    except (OSError, KeyError, ValueError):
        return None
    value = str(value).strip()
    return value or None


def resolve_env_file(cli_value, environ=None):
    """Choisit le fichier d'environnement a lire — rend (chemin|None, source).

    Precedence (#4901) : `--env-file` > variable ORGAN_ENV_FILE du processus
    > ORGAN_ENV_FILE de `HKCU\\Environment` (Windows, lecture seule — les
    sessions ouvertes avant la pose du pointeur) > defaut
    `~/.roo-state-manager/stall-detector.env`. La variable ne porte qu'un
    CHEMIN : aucun secret ne change de place. `--env-file ""` signifie
    toujours « aucun fichier » — il desactive AUSSI le pointeur, process
    comme registre, sinon un appelant qui veut explicitement se passer de
    fichier relirait la config du siege (meme garantie que `--ring-bearer ""`,
    review #4677).

    `source` vaut "cli", "pointer" ou "default" : "pointer" couvre la variable
    de process ET son repli registre (un meme contrat de source pour tous les
    consommateurs de la fonction — un label distinct ferait silencieusement
    dechirer les tests `source == "pointer"` des autres outils de la flotte) ;
    un chemin pointe qui n'existe pas doit avertir (le siege a declare une
    config qu'on ne trouve pas), tandis que le defaut absent reste muet
    (#4672).
    """
    env = os.environ if environ is None else environ
    if cli_value is not None:
        return str(cli_value).strip() or None, "cli"
    pointer = (env.get(ORGAN_ENV_POINTER) or "").strip()
    if pointer:
        return pointer, "pointer"
    pointer = read_hkcu_env_pointer()
    if pointer:
        return pointer, "pointer"
    return str(ORGAN_ENV_FILE), "default"


def load_organ_env_file(path, explicit=False):
    """Lit le fichier d'environnement de l'organe — rend (values, warning).

    Analyse uniquement des lignes nommees `CLE=valeur` (guillemets optionnels),
    jamais de sourcing shell. Fichier absent : pas un echec (#4672 — ai-01 n'a
    pas ce fichier, son bearer vient de l'environnement de son lanceur) : dict
    vide, pas de warning. SAUF si le chemin etait EXPLICITEMENT designe
    (`explicit=True`, pointeur ORGAN_ENV_FILE #4901) : un pointeur pendouillant
    signifie que le siege a declare une config introuvable, ce qui merite un
    warning — sans jamais imprimer de valeur secrete, le chemin seul est cite.
    Fichier present mais illisible, mal decode ou porteur de lignes
    inexploitables : warning, pour que l'appelant ne rende pas un « sain »
    confiant sur une configuration qu'il n'a pas pu lire ; le fail-closed
    existant (sans bearer, pas de lecture store) reste la garantie.
    Aucune valeur — lue ou non — n'apparait dans le warning ni dans une
    exception (seul le CHEMIN du fichier est cite, jamais son contenu).
    """
    if path is None or not str(path).strip():
        return {}, None
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        if explicit:
            return {}, (f"fichier d'environnement designe par "
                        f"{ORGAN_ENV_POINTER} introuvable ({p}) — aucun secret "
                        f"lu ; corriger le chemin du pointeur ou le retirer")
        return {}, None
    except (OSError, UnicodeDecodeError) as exc:
        return {}, (f"fichier d'environnement illisible ({p}) : "
                    f"{type(exc).__name__} — aucun secret n'en a ete lu")
    values = {}
    malformed = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if not m:
            if "=" in line:
                malformed += 1
            continue
        key, value = m.group(1), m.group(2).strip()
        if key not in _ORGAN_ENV_KEYS:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not value:
            malformed += 1
            continue
        values.setdefault(key, value)
    if malformed:
        return values, (f"fichier d'environnement partiellement inexploitable "
                        f"({p}) : {malformed} ligne(s) sans CLE=valeur valide")
    return values, None


def resolve_proxy_config(cli_url, cli_bearer, file_values):
    """Resolution de la config proxy (#4672), precedence explicite :

        CLI > environnement du processus > fichier d'environnement > defaut

    Accepte `MCP_PROXY_URL` et `MCP_PROXY_BASE_URL` (l'un comme l'autre, dans
    cet ordre) a chaque etage ou la cle existe. Bearer et URL se resolvent
    independamment : un CLI partiel garde la provenance du reste de la chaine.

    Un `--ring-bearer ""` EXPLICITE veut dire « aucun bearer » : il masque
    l'environnement ET le fichier. Une chaine de `or` sautait la valeur vide et
    reprenait le bearer ambiant — une suite de tests lancee dans un shell qui
    exporte un vrai bearer pouvait alors publier pour de bon (review #4677).
    Seul l'argument ABSENT (None) laisse parler les etages suivants.
    """
    file_values = file_values or {}
    if cli_bearer is not None:
        bearer = cli_bearer or None
    else:
        bearer = (os.environ.get("MCP_PROXY_BEARER")
                  or file_values.get("MCP_PROXY_BEARER"))
    url = (cli_url
           or os.environ.get("MCP_PROXY_URL")
           or os.environ.get("MCP_PROXY_BASE_URL")
           or file_values.get("MCP_PROXY_URL")
           or file_values.get("MCP_PROXY_BASE_URL")
           or "https://mcp-tools.myia.io")
    return url, bearer


def author_stamp_refused(text):
    """#5041 (suite) : le serveur a refuse le seul champ `author` (#4135).

    Texte mesure (`assertStampsMachine`, message-helpers.ts) :
    `Parametre "author" refuse : la machine « myia-web2 » n'est pas assertable
    sur ce process (ROOSYNC_TRUSTED_CALLER_IDS ne la liste pas).`

    Deux marqueurs independants -- le parametre nomme ET la raison : le refus
    du parametre `as` (autre chemin, autre texte) n'est pas confondu avec
    celui-ci, et un texte quelconque ne declenche pas de repli.
    """
    return (isinstance(text, str) and "assertable" in text
            and '"author"' in text)


def publish_ring(overdue, url, bearer, timeout=10.0, now=None,
                 seen_ring_entries=None, window_notices=None, author=None):
    """Poste la sonnerie. Rend `"posted"`, `"deduplicated"`, `"muted"` ou None.

    `"muted"` (#4896, decision (b)) : `build_ring_id` a rendu None — toutes
    les lanes du lot ont deja ete sonnees dans la tranche (ou le lot a
    retreci) : RIEN n'est poste, ce n'est ni un echec ni une livraison.
    `"deduplicated"` : le serveur a reconnu l'id (un autre passage, ou un
    autre siege, a deja sonne ce lot aujourd'hui) et n'a rien ecrit — la
    sonnerie EXISTE, c'est un succes. None : la sonnerie n'est pas partie.

    `window_notices` (#5002) : l'avis de sortie de fenetre de lecture, qui
    voyage avec la sonnerie pour atteindre le dashboard global — le stderr
    seul ne touche que la lane qui lance l'organe. L'appelant ne passe que
    les avis des escalades reparables (`window_exit_notices`,
    `repairable_only=True`) : la sonnerie ne nomme aucune escalade rangee a
    part.

    `author` (#5041) : la lane qui sonne (`ring_author`), pour que le
    recensement dise QUI a sonne. `None` : pas de champ -- l'estampille par
    defaut de l'hote, comme avant.

    Le resume « range a part » (un lot SANS panne reparable) n'est jamais
    poste depuis un passage FILTRE : `main` l'ecarte avant cet appel quand
    `--lane` est donne (#5232, review rx#5816) — ce resume ne nomme aucune
    lane et son empreinte est une constante par tranche.

    #5041 (suite) : l'auteur peut etre REFUSE par l'hote qui sert l'appel
    (`assertStampsMachine`, #4135). Mesure du 04/12 sur le chemin reel de la
    sonnerie : l'en-tete `x-roosync-as` n'a pas de lecteur (dernier maillon
    stdio), donc une lane absente de `ROOSYNC_TRUSTED_CALLER_IDS` ne peut pas
    se signer. Le refus n'ecrit RIEN : un SEUL repli sans `author` (meme
    `messageId`) est tente, le corps nomme la lane qui sonne
    (`ring_rung_by_line`), et le remede est dit sur stderr. Tout autre rejet
    serveur reste un echec (None), comme avant.
    """
    ring_id = build_ring_id(overdue, now=now,
                            seen_ring_entries=seen_ring_entries)
    if ring_id is None:
        return "muted"
    rung = (ring_lanes_already_posted(seen_ring_entries, now=now)
            if seen_ring_entries is not None else set())

    def arguments_for(author_value, rung_by=None):
        arguments = {
            "action": "append",
            "type": "global",
            "tags": ["ASK-USER", "DEGRADED-ESCALATION"],
            "content": build_ring_content(overdue,
                                          window_notices=window_notices,
                                          rung_lanes=rung, rung_by=rung_by),
            "messageId": ring_id,
        }
        if author_value:
            arguments["author"] = author_value
        return arguments

    call = _load_transport()
    # Le texte du refus n'est demande que s'il y a un `author` a sauver :
    # sans lui, le contrat fail-closed des autres appelants ne change pas.
    result = call(arguments_for(author), url, bearer, timeout=timeout,
                  client="degraded-escalations",
                  return_rejected_text=bool(author))
    if isinstance(result, str):
        if not (author and author_stamp_refused(result)):
            return None  # rejet serveur : rien n'est poste
        lane, _machine = _author_lane(author)
        print("WARNING: sonnerie : l'hote a refuse l'estampille d'auteur "
              f"({lane}) — repli SANS `author`, meme messageId ; remede : "
              "entree machine dans ROOSYNC_TRUSTED_CALLER_IDS du process RSM "
              "(#4135)", file=sys.stderr)
        result = call(arguments_for(None, rung_by=author), url, bearer,
                      timeout=timeout, client="degraded-escalations",
                      return_rejected_text=True)
        if isinstance(result, str):
            return None
    if result is None:
        return None
    try:
        envelope = leading_json(tool_result_text(result))
    except (TypeError, ValueError):
        return "posted"
    if isinstance(envelope, dict) and envelope.get("deduplicated") is True:
        return "deduplicated"
    return "posted"


def verdict(escalations):
    """(exit_code, reason). Contrat de sortie, en un seul endroit."""
    overdue = [e for e in escalations if e["status"] == "overdue"]
    waiting = [e for e in escalations if e["status"] == "waiting"]
    if overdue:
        # #4730 : le code ne change pas ; la raison dit seulement combien
        # d'echeances relevent d'un defaut que personne ne peut reparer.
        # #4729 : ... et combien relevent de la panne du lecteur de l'organe
        # lui-meme -- le compteur principal ne compte que la dette de
        # service (GO c.7032224803).
        host = sum(1 for e in overdue if e.get("known_defect"))
        reader = sum(1 for e in overdue
                     if e.get("reader_defect") and not e.get("known_defect"))
        parts = [f"{len(overdue)} echeance(s) depassee(s) sans [REPAIRED]"]
        if host:
            parts.append(f"dont {host} sur defaut connu de l'hote")
        if reader:
            parts.append(f"{reader} panne(s) du lecteur de l'organe")
        return 2, ", ".join(parts)
    if waiting:
        return 3, f"{len(waiting)} escalade(s) ouverte(s), dans les delais"
    return 0, "aucune escalade [DEGRADED]"


def escalation_lines(item, lane_label=None, note=None):
    """Les lignes de liste d'une escalade : sa marque selon son statut, puis
    son extrait.

    `lane_label` remplace la lane brute sur la premiere ligne et `note` s'y
    insere juste apres (#5232) : une escalade de lane non conforme se liste
    sous l'IDENTITE de sa lane, son chemin va sur la ligne `note`.
    """
    mark = {"overdue": "SONNERIE", "waiting": "ouverte", "repaired": "close "}[item["status"]]
    suffix = ""
    if item["status"] == "overdue" and item.get("known_defect"):
        # #4730 : du, mais hors de portee de toute lane.
        mark = "A-PART"
        suffix = f" [defaut connu de l'hote {item['known_defect']}]"
    elif item["status"] == "overdue" and item.get("reader_defect"):
        # #4729 : due, mais panne d'instrument, pas de service.
        mark = "A-PART"
        suffix = f" [{READER_DEFECT_LABEL}]"
    lines = [f"{mark:<8} {(lane_label or item['lane']):<38} postee "
             f"{item['posted']} echeance {item['deadline']}"]
    if note:
        lines.append(f"         {note}")
    lines.append(f"         {item['excerpt'][:120]}{suffix}")
    # #4857 : une fermeture vue sous une forme NON rapprochable se
    # DECLARE — jamais de silence sur pourquoi l'escalade reste ouverte.
    if item["status"] != "repaired" and item.get("unreconciled_repairs"):
        forms = ", ".join(item["unreconciled_repairs"])
        lines.append(f"         [lane non rapprochee] [REPAIRED] vu(s) sous {forms} — "
                     f"forme slugifiee, non rapprochable ; re-poster avec workspace "
                     f"explicite")
    # #5002 : ouverte, et sa derniere copie lisible a une date de sortie.
    if item["status"] != "repaired" and item.get("window_exit"):
        lines.append(f"         [fenetre de lecture] derniere copie : archive "
                     f"{item['archive']} ; sortie a {item['window_exit']} — "
                     f"sans [REPAIRED] ni re-post, plus lue ni sonnee ensuite (#5002)")
    return lines


def report(escalations, code, reason, as_json, stream=None,
           read_telemetry=None, scope_notices=None, window_notices=None,
           census=None, inline_repairs=None, unmeasured=None,
           lane_summary=None, inline_with_marker=None,
           apart_lanes=None, apart_summary=None, message_ids=None):
    # #5232 : `apart_lanes` = identites des lanes NON CONFORMES (nom d'espace
    # = chemin), `apart_summary` leur compte par statut (avec `lane_summary`
    # seulement), `message_ids` l'id du message de chaque declaration. Leurs
    # escalades restent dans `escalations` — donc dans le total — et se
    # listent a part.
    apart_lanes = set(apart_lanes or ())
    apart_summary = apart_summary or {}
    message_ids = message_ids or {}
    # stream resolu a l'APPEL, pas au def : un defaut `stream=sys.stdout` est
    # evalue au chargement du module — un test (ou un appelant) qui redirige
    # sys.stdout ecrirait quand meme dans le vrai stdout (#4729, trouve en
    # testant la telemetrie JSON).
    stream = sys.stdout if stream is None else stream
    # #5756 / #5178 : les compteurs sont tires des memes listes que les
    # lignes — un compteur et ses lignes ne peuvent pas diverger.
    inline_repairs = list(inline_repairs or [])
    inline_with_marker = list(inline_with_marker or [])
    unmeasured = list(unmeasured or [])
    inline_count = len(inline_repairs)
    # Les trois FORMES d'ecriture, en occurrences (un [REPAIRED] peut en
    # porter plusieurs) ; `portee-lue` compte les [REPAIRED] qui portent
    # EN OUTRE une ligne de portee lue — ils ne ferment pas toute la lane et
    # ne sont donc PAS des cas « ferme toute la lane » (review rx#5816).
    inline_forms = {"token": 0, "decorated": 0, "body": 0}
    for _, _, occurrences in inline_repairs:
        for _, form in occurrences:
            if form in inline_forms:
                inline_forms[form] += 1
    inline_token_count = inline_forms["token"]
    inline_decorated_count = inline_forms["decorated"]
    inline_body_count = inline_forms["body"]
    inline_marker_count = len(inline_with_marker)
    unmeasured_count = len(unmeasured)
    # Le compteur garde le TOTAL ; les lignes ne portent que les fermetures
    # postees depuis l'ANNONCE de la forme (review rx#5816).
    unmeasured_since_count = sum(1 for _, moment, _ in unmeasured
                                 if moment >= MEASURE_FORM_ANNOUNCED)
    inline_notices = inline_notices_for(inline_repairs)
    measurement_lines = measurement_notices_for(unmeasured,
                                                since=MEASURE_FORM_ANNOUNCED)
    counts = {status: sum(1 for e in escalations if e["status"] == status)
              for status in ("overdue", "waiting", "repaired")}
    if as_json:
        totals = dict(counts)
        # #4730 : sous-compte des defauts connus de l'hote -- une lecture
        # machine doit distinguer ce qu'aucune lane ne peut reparer.
        totals["overdue_known_defect"] = sum(
            1 for e in escalations
            if e["status"] == "overdue" and e.get("known_defect"))
        # #4729 : sous-compte des pannes du lecteur -- une lecture machine
        # distingue la dette de service de la dette d'instrument.
        totals["overdue_reader_defect"] = sum(
            1 for e in escalations
            if e["status"] == "overdue" and e.get("reader_defect")
            and not e.get("known_defect"))
        # #5756 / #5178 : les deux compteurs qui decident sur un nombre.
        # `inline_scope_repairs` et `inline_scope_with_marker_line` comptent
        # des [REPAIRED] ; les trois formes comptent des OCCURRENCES ; le
        # deuxieme chiffre des fermetures, celles POSTEES depuis l'annonce.
        totals["inline_scope_repairs"] = inline_count
        totals["inline_scope_on_token_line"] = inline_token_count
        totals["inline_scope_decorated_line"] = inline_decorated_count
        totals["inline_scope_in_body"] = inline_body_count
        totals["inline_scope_with_marker_line"] = inline_marker_count
        totals["closures_without_measurement"] = unmeasured_count
        totals["closures_without_measurement_since"] = unmeasured_since_count
        totals["measure_form_announced"] = MEASURE_FORM_ANNOUNCED_DATE
        payload = {"exit": code, "reason": reason, "totals": totals,
                   "escalations": escalations,
                   # #4746 : ce qu'un [REPAIRED] sans portee a ferme.
                   "repair_notices": repair_notices(escalations),
                   # #4990 : les portees qui ne nomment aucune escalade.
                   "scope_notices": list(scope_notices or []),
                   # #5756 : les portees ecrites hors de leur ligne — non lues.
                   "inline_scope_notices": inline_notices,
                   # #5178 : les [REPAIRED] qui ne citent aucune mesure.
                   "measurement_notices": measurement_lines,
                   # #5002 : les escalades ouvertes qui sortent de la fenetre.
                   "window_exit_notices": list(window_notices or [])}
        # #5232 : le resume par lane — la machine lit les echeances de
        # chaque lane, meme quand la sortie ne montre qu'une lane.
        if lane_summary is not None:
            payload["lanes"] = lane_summary
        if apart_summary:
            # #5232 : les lanes non conformes — comptees dans `totals`, hors
            # `lanes`, donc hors nombre des lanes en retard.
            payload["nonconforming_lanes"] = apart_summary
        if census is not None:
            # #5002 : le census du journal - servi, ou pourquoi il ne l'est pas.
            payload["census"] = census
        if read_telemetry is not None:
            # #4729 (piste 2) : les chiffres de lecture dans le verdict
            # machine — « store lent » vs « store mort » se distingue en
            # lisant la sortie, pas en rejouant la passe.
            payload["read_telemetry"] = read_telemetry.snapshot()
        # #5149 : le rapport doit avoir QUITTE le processus avant la ligne
        # temoin. Redirige, stdout est mis en tampon ; stderr ne l'est pas —
        # la ligne `ring:` ecrite juste apres precedait la derniere tranche
        # du rapport et se collait mi-ligne dans un `> fichier 2>&1`.
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream,
              flush=True)
        return
    if census is not None:
        # #5002 : dire si les declarations de plus de 48 h ont ete lues.
        paged = census.get("paged") or {}
        paged_note = (" ; lue(s) en pages : " + ", ".join(
            f"{key} ({count})" for key, count in sorted(paged.items()))
            if paged else "")
        if census.get("served"):
            print(f"[census] journal PG lu cle par cle : {census['count']} "
                  f"ligne(s) marquee(s), de n'importe quel age "
                  f"({census['keys']} cle(s), {census['elapsed_s']} s)"
                  f"{paged_note}")
        elif census.get("unserved"):
            print(f"[census] PARTIEL — {census['count']} ligne(s) marquee(s) lue(s) ; "
                  f"{census['reason']}{paged_note} ; une escalade archivee hors "
                  f"de la fenetre dans ces cles reste invisible")
        else:
            print(f"[census] NON servi — {census.get('reason') or census.get('instrument_error')}"
                  f" ; une escalade archivee hors de la fenetre reste invisible")
    for item in escalations:
        # #5232 : une lane non conforme se liste APRES, dans sa section.
        if lane_identity(item["lane"]) in apart_lanes:
            continue
        for line in escalation_lines(item):
            print(line)
    # #5232 (decision ai-01 27/12) : les lanes au nom d'espace = chemin ont
    # une section a part — leur compte, l'id du message, le dernier dossier du
    # chemin. Elles ne comptent pas parmi les lanes en retard ; leurs
    # escalades restent dans le total — rien ne se ferme en silence.
    apart_items = [item for item in escalations
                   if lane_identity(item["lane"]) in apart_lanes]
    if apart_items:
        print(f"[lane non conforme] "
              f"{len({lane_identity(item['lane']) for item in apart_items})} "
              f"lane(s) au nom d'espace = chemin, {len(apart_items)} "
              f"escalade(s) — comptee(s) dans le total, hors nombre des lanes "
              f"en retard")
        for item in apart_items:
            for line in escalation_lines(
                    item, lane_identity(item["lane"]),
                    nonconforming_item_note(item, message_ids)):
                print(line)
    # #4746 : la lane voit ce qu'un [REPAIRED] SANS portee vient de fermer
    # (N >= 2 seulement — une fermeture unique est le cas nominal).
    for notice in repair_notices(escalations):
        print(notice)
    # #4990 : une portee qui ne nomme rien ne ferme rien — et le dit.
    for notice in scope_notices or []:
        print(notice)
    # #5756 : une portee ecrite hors de sa ligne n'est pas lue : ce
    # [REPAIRED] ferme toute la lane. Le comportement ne change pas — l'organe
    # le dit. Seule la forme sur la ligne du jeton a une ligne ; les deux
    # autres formes et les [REPAIRED] qui portent une portee lue sont COMPTEES
    # (ligne `constats`, JSON).
    for notice in inline_notices:
        print(notice)
    # #5178 : un [REPAIRED] qui ne cite aucune mesure d'apres-geste — les
    # seuls postes depuis l'ANNONCE de la forme ; le total est compte ci-dessous.
    for notice in measurement_lines:
        print(notice)
    # #5232 : la lane qui filtre voit quand meme les echeances des AUTRES —
    # une ligne, pas la flotte entiere : la regle qui demande a chaque lane de
    # voir les echeances des autres reste vraie meme en filtrant.
    if lane_summary is not None:
        ranked = sorted(((row["overdue"], lane) for lane, row
                         in lane_summary.items() if row["overdue"]),
                        reverse=True)
        # #5232 : le TOTAL garde les escalades des lanes non conformes —
        # jamais retirees ; elles ne comptent pas parmi les lanes en retard
        # et se nomment dans leur clause.
        apart_ranked = sorted(((row["overdue"], lane) for lane, row
                               in apart_summary.items() if row["overdue"]),
                              reverse=True)
        total = (sum(row["overdue"] for row in lane_summary.values())
                 + sum(count for count, _lane in apart_ranked))
        detail = ", ".join(f"{lane} ({count})" for count, lane in ranked[:10])
        if len(ranked) > 10:
            detail += f" (+{len(ranked) - 10} autre(s) lane(s))"
        clause = ""
        if apart_ranked:
            apart_detail = ", ".join(f"{lane} ({count})"
                                     for count, lane in apart_ranked[:10])
            if len(apart_ranked) > 10:
                apart_detail += (f" (+{len(apart_ranked) - 10} "
                                 f"autre(s) lane(s))")
            clause = (f" ; dont {sum(count for count, _lane in apart_ranked)} "
                      f"sur {len(apart_ranked)} lane(s) non conforme(s) "
                      f"(nom d'espace = chemin) : {apart_detail}")
        print(f"flotte — {total} echeance(s) depassee(s) sur "
              f"{len(lane_summary) + len(apart_summary)} lane(s) lue(s)"
              f"{clause} ; en retard : "
              f"{detail or 'aucune'}", flush=True)
    # #5756 / #5178 : les constats de la passe sur LEUR ligne, avant le
    # verdict — le verdict reste le dernier mot du rapport (et garde sa
    # forme : la ligne de temoin de la sonnerie vient apres, elle). Cette
    # ligne sort sur TOUTE passe (pas seulement avec `--lane`).
    # `portee-hors-ligne` et `portee-lue` comptent des [REPAIRED] ; les trois
    # formes du « dont » comptent des occurrences.
    print(f"constats — portee-hors-ligne={inline_count} "
          f"(occurrences : {inline_token_count} sur la ligne du jeton, "
          f"{inline_decorated_count} seule(s) sur sa ligne decoree(s), "
          f"{inline_body_count} dans le corps) "
          f"portee-lue={inline_marker_count} "
          f"fermetures-sans-mesure={unmeasured_count} "
          f"(dont {unmeasured_since_count} depuis "
          f"{MEASURE_FORM_ANNOUNCED_DATE})", flush=True)
    # #5149 : meme raison que la branche JSON — tout ce qui s'ecrit sur
    # stderr apres le rapport (lignes `ring:`, `ERROR:`, resume `[organ] fin`)
    # doit le suivre dans un flux fusionne.
    print(f"\n{reason} — overdue={counts['overdue']} waiting={counts['waiting']} "
          f"repaired={counts['repaired']}", flush=True)


def selftest():
    """Fixtures locales : aucun acces G:, aucun reseau."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cases = {
            "clean.md": """## Intercom (1 messages)

### [2026-11-03T10:00:00.000Z] myia-a|ws
[tags: DONE]

[DONE] cycle normal, rien de degrade
""",
            "waiting.md": """### [2026-11-03T10:00:00.000Z] myia-b|ws

[DEGRADED] jupyter-papermill muet, escalade immediate
""",
            "overdue.md": """### [2026-11-02T08:00:00.000Z] myia-c|ws
[tags: DEGRADED]

[DEGRADED] MCP sk-agent absent
""",
            "repaired.md": """### [2026-11-03T02:00:00.000Z] myia-d|ws

[DEGRADED] searxng muet

### [2026-11-03T03:00:00.000Z] myia-d|ws

[REPAIRED] searxng repond, 2 outils
""",
            "done-is-not-repair.md": """### [2026-11-02T08:00:00.000Z] myia-e|ws

[DEGRADED] playwright muet

### [2026-11-03T03:00:00.000Z] myia-e|ws

[DONE] cycle termine, 1 PR
""",
            "word-boundary.md": """### [2026-11-03T02:00:00.000Z] myia-f|ws

[DEGRADED-FIXED] une forme voisine ne doit pas compter
""",
            # Review #4519 point a — les deux posts REELS du 03/11 qui citaient
            # le tag en pleine prose : aucun des deux n'est une declaration.
            # Ce sont eux qui produisaient les escalades fantomes.
            "mention-done.md": """### [2026-11-03T02:00:00.000Z] myia-ai-01|roo-extensions
[tags: DONE]

[DONE] c.57 termine. Rappel : la lane po-2026 a poste `[DEGRADED]` mcp muet
sur son dashboard, l'echeance court.
""",
            "mention-review.md": """### [2026-11-03T02:30:00.000Z] myia-po-2026|nanoclaw
[tags: REPLY]

Review rendue : le tag `[DEGRADED]` du post de 16:53 est bien une escalade,
l'organe doit la compter.
""",
            # Point a, temoin positif : la ligne [tags:] SEULE declare, meme
            # sans token ouvrant le corps (forme de production des posts tagges).
            "declaration-tags.md": """### [2026-11-03T10:00:00.000Z] myia-g|ws
[tags: DEGRADED]

environnement degrade : jupyter-papermill muet depuis le preflight
""",
            # Point b — la sonnerie elle-meme (tags ASK-USER + DEGRADED-ESCALATION,
            # texte portant deliberement des tokens litteraux comme les anciennes
            # sonneries en contenaient) ne ferme PAS l'escalade de sa lane et
            # n'en OUVRE pas une nouvelle.
            "self-ring.md": """### [2026-11-02T08:00:00.000Z] myia-h|ws
[tags: DEGRADED]

[DEGRADED] sk-agent absent

### [2026-11-03T08:30:00.000Z] myia-h|ws
[tags: ASK-USER, DEGRADED-ESCALATION]

[ASK-USER][DEGRADED-ESCALATION] 1 escalade(s) non reparee(s). une declaration
[REPAIRED] par la lane fermerait l'escalade. Extrait : sk-agent absent.
""",
            # #4730 : escalade d'un defaut CONNU de l'hote (worktree
            # d'isolation des sous-agents refuse par le harnais, #3345),
            # paraphrasant un post reel. Due comme les autres, rangee a part.
            "host-defect.md": """### [2026-11-02T08:00:00.000Z] myia-i|ws

[DEGRADED] Isolation sous-agent : deux creations de worktree refusees par
le harnais au motif que Git resoudrait hors isolation
""",
        }
        for name, text in cases.items():
            (root / name).write_text(text, encoding="utf-8")

        now = parse_ts("2026-11-03T09:00:00Z")

        def evaluate(name):
            entries, errors = load_entries([root / name])
            assert not errors, errors
            return verdict(collect_escalations(entries, now))

        assert evaluate("clean.md")[0] == 0, evaluate("clean.md")
        assert evaluate("waiting.md")[0] == 3, evaluate("waiting.md")
        assert evaluate("overdue.md")[0] == 2, evaluate("overdue.md")
        assert evaluate("repaired.md")[0] == 0, evaluate("repaired.md")
        # Le point du mandat : un [DONE] ne consacre pas une sortie degradee.
        assert evaluate("done-is-not-repair.md")[0] == 2, evaluate("done-is-not-repair.md")
        assert evaluate("word-boundary.md")[0] == 0, evaluate("word-boundary.md")
        # Review #4519 point a — les deux posts reels qui citaient le tag en
        # prose : PAS des declarations, PAS d'escalade fantome.
        assert evaluate("mention-done.md")[0] == 0, evaluate("mention-done.md")
        assert evaluate("mention-review.md")[0] == 0, evaluate("mention-review.md")
        # Point a, temoin positif : la ligne [tags:] seule declare.
        assert evaluate("declaration-tags.md")[0] == 3, evaluate("declaration-tags.md")
        # Point b — la sonnerie de sa propre lane ne ferme pas son alarme
        # (tokens litteraux dans le corps + tag DEGRADED-ESCALATION) et n'en
        # ouvre pas une nouvelle : exactement UNE escalade, toujours due.
        self_ring = collect_escalations(load_entries([root / "self-ring.md"])[0], now)
        assert len(self_ring) == 1 and self_ring[0]["status"] == "overdue", self_ring
        # Point b — le texte de la sonnerie ne porte AUCUN token de declaration,
        # meme quand l'extrait de l'escalade en cite (mention en pleine prose).
        noisy = collect_escalations(load_entries([root / "self-ring.md"])[0], now)
        noisy[0]["excerpt"] = "escalade `[DEGRADED]` citee puis `[REPAIRED]` en prose"
        assert not DECLARATION_TOKEN_RE.search(build_ring_content(noisy)), \
            build_ring_content(noisy)

        # L'echeance est derivee du poste, pas declaree par l'agent.
        entries, _ = load_entries([root / "overdue.md"])
        item = collect_escalations(entries, now)[0]
        assert item["deadline"] == "2026-11-03T08:00:00Z", item  # 02/11 08:00Z + 2 * 12 h
        early = collect_escalations(entries, parse_ts("2026-11-03T07:59:59Z"))[0]
        assert early["status"] == "waiting", early

        # Un dossier illisible est une erreur d'instrument, pas un « rien a signaler ».
        entries, errors = load_entries([root / "absent.md"])
        assert entries == [] and errors, (entries, errors)

        # Idempotence : meme lot -> meme id dans la meme journee, id neuf le lendemain.
        overdue = collect_escalations(entries=load_entries([root / "overdue.md"])[0],
                                      now=now)
        assert build_ring_id(overdue, now=1750000000) == build_ring_id(overdue, now=1750000100)
        assert build_ring_id(overdue, now=1750000000) != build_ring_id(overdue, now=1750100000)

        # #4730 -- un defaut CONNU de l'hote (RX160 (a)) : reconnu a la citation
        # de l'issue ou a la conjonction worktree + refus + isolation/sous-agent,
        # jamais a "worktree" seul. Textes paraphrases des posts reels.
        for text in (
            "Comparatif thinking : creation de sous-agent isole refusee par le "
            "harnais (resolution git du worktree vers un chemin exterieur), "
            "deux tentatives",
            "Diagnostic isolation : git rev-parse depuis chacun des deux "
            "worktrees refuses rend son propre dossier comme top-level",
            "Isolation sous-agent : deux creations de worktree refusees par "
            "le harnais au motif que Git resoudrait hors isolation",
            "Delegation Agent avec isolation worktree refusee par la garde : "
            "core.worktree redirect, les commandes ecriraient hors du worktree",
            "defaut connu #3345, worktree refuse",
        ):
            assert classify_known_host_defect(text) == "#3345", text
        for text in (
            "inbox RooSync fail-closed pg-unavailable",
            "le MCP playwright n'est pas joignable",
            "D: mesure a 87,94 Gio libres",
            "worktree nettoye, cycle repris",
            "worktree refuse, sans responsable designe",
            "git worktree remove refuse : worktree sale, l'agent relance",
        ):
            assert classify_known_host_defect(text) is None, text
        # Frontiere de chiffre : `#33450` n'est pas `#3345`.
        assert classify_known_host_defect("#33450 autre defaut") is None
        assert classify_known_host_defect("") is None
        # Temoin negatif : une escalade ordinaire n'est pas classee.
        assert overdue[0]["known_defect"] is None, overdue[0]

        # Rien ne le declare repare : le defaut de l'hote reste une escalade DUE.
        host_items = collect_escalations(load_entries([root / "host-defect.md"])[0], now)
        assert len(host_items) == 1, host_items
        assert host_items[0]["known_defect"] == "#3345", host_items
        assert host_items[0]["status"] == "overdue", host_items
        assert verdict(host_items) == (
            2, "1 echeance(s) depassee(s) sans [REPAIRED], dont 1 sur defaut "
               "connu de l'hote"), verdict(host_items)
        # Lot mixte : le compte porte sur TOUTES les echeances, le "dont" sur
        # les seuls defauts de l'hote.
        mixed = overdue + host_items
        assert verdict(mixed) == (
            2, "2 echeance(s) depassee(s) sans [REPAIRED], dont 1 sur defaut "
               "connu de l'hote"), verdict(mixed)

        # #4730/#5041 -- le defaut connu de l'hote est un COMPTE par classe
        # dans l'en-tete : aucune ligne, aucun extrait ; la panne reparable
        # garde sa ligne ; et la sonnerie ne porte aucun token.
        ring = build_ring_content(mixed)
        assert "- myia-c|ws — degrade depuis" in ring, ring
        assert ("1 autre(s) rangee(s) a part : defaut connu de l'hote "
                "(#3345 x1), qu'aucune lane ne peut reparer") in ring, ring
        assert "myia-i|ws" not in ring, ring
        assert not DECLARATION_TOKEN_RE.search(ring), ring
        # Lot SANS panne reparable : entete dediee, jamais un "0 escalade(s)"
        # qui laisserait croire a un lot propre, sans nommer les lanes.
        host_ring = build_ring_content(host_items)
        assert host_ring.startswith(
            "[ASK-USER][DEGRADED-ESCALATION] aucune panne reparable en retard "
            "; 1 escalade(s) rangee(s) a part (1 defaut connu de l'hote : "
            "#3345 x1, 0 panne du lecteur)."), host_ring
        assert "myia-i|ws" not in host_ring, host_ring
        # Les tokens cites en prose restent assainis.
        noisy_host = [dict(host_items[0],
                           excerpt="defaut `[DEGRADED]` puis `[REPAIRED]` en prose")]
        assert not DECLARATION_TOKEN_RE.search(build_ring_content(noisy_host)), \
            build_ring_content(noisy_host)

        # #4730 -- l'empreinte porte le lot REPARABLE : une escalade de defaut
        # connu qui s'ajoute ne re-sonne pas le meme jour...
        assert build_ring_id(overdue, now=1750000000) == \
            build_ring_id(mixed, now=1750000000)
        # ... les resumes sans reparable partagent une cle par tranche.
        assert build_ring_id(host_items, now=1750000000) == build_ring_id(
            [dict(host_items[0], posted="2026-11-02T23:00:00Z")], now=1750000000)

        # Sortie : la marque A-PART (texte) et le sous-compte (JSON).
        text_out = io.StringIO()
        with contextlib.redirect_stdout(text_out):
            report(mixed, *verdict(mixed), False)
        assert "A-PART" in text_out.getvalue(), text_out.getvalue()
        assert "[defaut connu de l'hote #3345]" in text_out.getvalue(), \
            text_out.getvalue()
        json_out = io.StringIO()
        report(mixed, *verdict(mixed), True, stream=json_out)
        totals = json.loads(json_out.getvalue())["totals"]
        assert totals["overdue_known_defect"] == 1, totals

        # ---------------------------------------------------------- #4729 --
        # Pannes du LECTEUR de l'organe (exit 1) : rangees a part comme les
        # defauts d'hote, mais reparables par le siege (--env-file). Textes
        # paraphrases des posts reels du 19/11 (ai-01:CoursIA 12:57Z, EPITA
        # 17:48Z, ai-01:claudish, po-2027:roo-extensions 11:17Z).
        for text in (
            "CoursIA ai-01 : check-degraded-escalations.py rc=1, lecteur PG "
            "non configure dans ce siege",
            "Le controle des echeances depuis le siege EPITA retourne 1 : le "
            "processus ne lit pas PG, `MCP_PROXY_Bearer` absent du shell",
            "Contrrole reconfirme : check-degraded-escalations.py ne lit pas "
            "PG sur ai-01:claudish et signale son miroir perime",
            "Instrument check-degraded-escalations.py sur myia-po-2027 : deux "
            "passes completes terminent exit 1, aucun verdict 0/2/3 opposable",
            "organe exit 1 : lecteur PG absent du processus",
        ):
            assert classify_reader_defect(text), repr(text)
        for text in (
            "PG down : l'export exit 1, le store ne repond plus",  # service
            "le runner Docker exit 1, image miroir relancee a la main",  # service
            "rc=1 du build CI, tests casses",  # pas de vocabulaire lecteur
            "D: mesure a 87,94 Gio libres",
            "l'organe a sonne 30 echeances ce matin",  # pas de panne lecteur
            # Review ai-01 20/11 : l'instrument sain cite sans echec, la
            # panne de SERVICE rapportee, et « lecteur » d'autre chose.
            "check-degraded-escalations.py a sonne 30 echeances ce matin, "
            "tout va bien",
            "L'organe de controle a detecte : PG down, export en echec",
            "le lecteur de videos rend exit 1",
            "",
        ):
            assert not classify_reader_defect(text), repr(text)
        # Frontiere de mot : « pgadmin » contient « pg » sans etre le store,
        # rc=15 n'est pas « rc=1 » (review ai-01 20/11 : chatgpt ne
        # contient pas « pg » et ne temoigne de rien).
        assert not classify_reader_defect("migration pgadmin terminee, rc=15")

        # Fixture : une escalade d'instrument (overdue) + une de service.
        (root / "reader-defect.md").write_text(
            "### [2026-11-02T08:00:00.000Z] myia-j|ws\n\n"
            "[DEGRADED] Instrument check-degraded-escalations.py : rc=1, "
            "lecteur PG non configure dans ce siege\n\n"
            "### [2026-11-02T08:30:00.000Z] myia-k|ws\n\n"
            "[DEGRADED] Pile vLLM injoignable : modeles en 500 depuis 6 h\n",
            encoding="utf-8")
        reader_items = collect_escalations(
            load_entries([root / "reader-defect.md"])[0], now)
        assert len(reader_items) == 2, reader_items
        by_lane = {i["lane"]: i for i in reader_items}
        assert by_lane["myia-j|ws"]["reader_defect"] is True, by_lane
        assert by_lane["myia-k|ws"]["reader_defect"] is False, by_lane
        # Toutes deux DUES (exit 2) -- le statut ne change pas, seule la
        # decomposition change.
        assert verdict(reader_items) == (
            2, "2 echeance(s) depassee(s) sans [REPAIRED], "
               "1 panne(s) du lecteur de l'organe"), verdict(reader_items)
        # Le critere du GO : seule la seconde reste dans le compteur
        # principal -- l'empreinte porte le lot de service.
        assert build_ring_id(reader_items, now=1750000000) == build_ring_id(
            [by_lane["myia-k|ws"]], now=1750000000)
        # La sonnerie : panne de service en ligne, la panne du lecteur en
        # COMPTE avec son remede dans l'en-tete (#5041), aucun token.
        ring = build_ring_content(mixed + reader_items)
        assert "- myia-c|ws — degrade depuis" in ring, ring
        assert ("1 rangee(s) a part : panne du lecteur de l'organe (exit 1), "
                "remede siege") in ring, ring
        assert "remede" in ring and "--env-file" in ring, ring
        assert "[lecteur]" not in ring and "myia-j|ws" not in ring, ring
        assert not DECLARATION_TOKEN_RE.search(ring)

        # #5041 -- la sonnerie tient sous le seuil de decoupage du dashboard
        # (4096 OCTETS) sur un lot large : une ligne par lane, le range-a-part
        # en comptes, les avis de sortie de fenetre mot pour mot.
        wide = [dict(overdue[0], lane=f"myia-ws-{index:02d}|ws",
                     posted=f"2026-11-0{1 + index % 9}T00:00:00Z",
                     excerpt=f"panne {index} " + "x" * 150)
                for index in range(24)]
        wide += [dict(host_items[0], lane=f"myia-host-{index}|ws")
                 for index in range(40)]
        wide += [dict(by_lane["myia-j|ws"], lane=f"myia-reader-{index}|ws")
                 for index in range(6)]
        wide_ring = build_ring_content(
            wide, window_notices=["a|ws postee t (overdue) : sortie a t+8h "
                                  "(#5002)"] * 8)
        assert _utf8_len(wide_ring) <= RING_MAX_BYTES, _utf8_len(wide_ring)
        assert all(f"- myia-ws-{index:02d}|ws — " in wide_ring
                   for index in range(24)), wide_ring
        assert "#3345 x40" in wide_ring, wide_ring
        assert "6 rangee(s) a part : panne du lecteur" in wide_ring, wide_ring
        # Des qu'il y a une panne reparable, aucune lane du range-a-part
        # n'a de ligne : les 40 + 6 ne pesent que leurs comptes.
        assert "myia-host-" not in wide_ring and "myia-reader-" not in wide_ring, \
            wide_ring
        # Sortie texte : marque A-PART + suffixe ; JSON : sous-compte. La
        # branche texte de report() ecrit sur sys.stdout resolu a l'appel
        # (stream= n'affecte que la branche JSON, #4729) : redirect_stdout.
        text_out = io.StringIO()
        with contextlib.redirect_stdout(text_out):
            report(reader_items, *verdict(reader_items), False)
        assert "A-PART" in text_out.getvalue(), text_out.getvalue()
        assert "[panne du lecteur de l'organe (exit 1)]" in \
            text_out.getvalue(), text_out.getvalue()
        json_out = io.StringIO()
        report(reader_items, *verdict(reader_items), True, stream=json_out)
        totals = json.loads(json_out.getvalue())["totals"]
        assert totals["overdue"] == 2, totals
        assert totals["overdue_reader_defect"] == 1, totals
        assert totals["overdue_known_defect"] == 0, totals

        # MUTANT (#4729, critere de fin du GO) : classification RETIREE --
        # les marqueurs vides, la meme fixture doit cesser d'etre rangie a
        # part. Le temoin rougit : sans classe, l'instrument revient dans
        # le compteur principal et le verdict perd sa decomposition.
        saved = (globals()["READER_DEFECT_EXIT_MARKERS"],
                 globals()["READER_DEFECT_READER_MARKERS"],
                 globals()["READER_DEFECT_READ_FAILURE_MARKERS"],
                 globals()["READER_DEFECT_ORGAN_NAMES"],
                 globals()["READER_DEFECT_STORE_MARKERS"])
        try:
            globals()["READER_DEFECT_EXIT_MARKERS"] = ()
            globals()["READER_DEFECT_READER_MARKERS"] = ()
            globals()["READER_DEFECT_READ_FAILURE_MARKERS"] = ()
            globals()["READER_DEFECT_ORGAN_NAMES"] = ()
            globals()["READER_DEFECT_STORE_MARKERS"] = ()
            assert classify_reader_defect(
                "check-degraded-escalations.py rc=1, lecteur PG absent") is False
            mutant_items = collect_escalations(
                load_entries([root / "reader-defect.md"])[0], now)
            mutant_by_lane = {i["lane"]: i for i in mutant_items}
            assert mutant_by_lane["myia-j|ws"]["reader_defect"] is False
            assert verdict(mutant_items) == (
                2, "2 echeance(s) depassee(s) sans [REPAIRED]"), \
                verdict(mutant_items)
            assert build_ring_id(mutant_items, now=1750000000) != \
                build_ring_id(reader_items, now=1750000000)
        finally:
            (globals()["READER_DEFECT_EXIT_MARKERS"],
             globals()["READER_DEFECT_READER_MARKERS"],
             globals()["READER_DEFECT_READ_FAILURE_MARKERS"],
             globals()["READER_DEFECT_ORGAN_NAMES"],
             globals()["READER_DEFECT_STORE_MARKERS"]) = saved
        # Le mutant rendu : la classification est bien revenue.
        assert classify_reader_defect("organe rc=1, lecteur PG absent")

        # #4643 — dedoublonnage crossPost : la MEME declaration (meme lane,
        # meme horodatage) servie par deux dashboards n'ouvre QU'UNE escalade.
        crossposted = (load_entries([root / "overdue.md"])[0]
                       + load_entries([root / "overdue.md"])[0])
        doubled = collect_escalations(crossposted, now)
        assert len(doubled) == 1, doubled
        # Et deux declarations d'une meme lane a deux instants differents
        # restent deux escalades distinctes (le dedup ne fusionne pas tout).
        twice = (load_entries([root / "overdue.md"])[0]
                 + load_entries([root / "waiting.md"])[0])
        assert len(collect_escalations(twice, now)) == 2

        # #4643 — enveloppe archive : la forme archiveData se parse comme le
        # vivant (champs + union des tags du corps), l'echec est fail-closed.
        archive_envelope = json.dumps({
            "success": True, "action": "read_archive",
            "archiveData": {"key": "workspace-x",
                            "archivedAt": "2026-11-03T04:00:00.001Z",
                            "messageCount": 1,
                            "messages": [{
                                "id": "m-1", "timestamp": "2026-11-03T02:00:00Z",
                                "author": {"machineId": "myia-a", "workspace": "ws"},
                                "content": "[REPAIRED] tout est revenu"}]}})
        archived = entries_from_archive_json(archive_envelope)
        assert len(archived) == 1 and is_repaired(archived[0]), archived
        try:
            entries_from_archive_json(
                json.dumps({"success": False, "error": "store inaccessible"}))
            raise AssertionError("enveloppe archive en echec doit lever")
        except ValueError:
            pass
        try:
            entries_from_archive_json("## Intercom (pas du JSON)")
            raise AssertionError("reponse archive non-JSON doit lever")
        except ValueError:
            pass

        # #4643 — listing d'archives : None (illisible) se distingue de []
        # (dashboard sans archive, legitime).
        listing = json.dumps({"success": True, "archives": [
            "workspace-x-2026-11-03T04-00-00.md",
            "workspace-x-2026-10-01T00-00-00.md"]})
        assert archive_names_from_listing(
            {"content": [{"type": "text", "text": listing}]}) == [
            "workspace-x-2026-11-03T04-00-00.md",
            "workspace-x-2026-10-01T00-00-00.md"]
        assert archive_names_from_listing(
            {"content": [{"type": "text", "text": json.dumps(
                {"success": True, "archives": []})}]}) == []
        assert archive_names_from_listing(None) is None

        # #4981 — le listing DIT sa fenetre PG ; une liste partielle ne se
        # lit jamais « fenetre complete » (fail-open, web1 29/11).
        gap_listing = {"content": [{"type": "text", "text": json.dumps({
            "success": True, "archives": ["workspace-x-2026-11-03T04-00-00.md"],
            "pgArchiveWindow": "timeout"})}]}
        assert archive_listing_pg_window(gap_listing) == "timeout"
        assert archive_listing_pg_window(
            {"content": [{"type": "text", "text": listing}]}) is None
        assert archive_listing_pg_window_is_transient("timeout")
        assert archive_listing_pg_window_is_transient("error")
        assert not archive_listing_pg_window_is_transient("no-url")
        assert not archive_listing_pg_window_is_transient("complete")
        assert not archive_listing_pg_window_is_transient(None)

        # #4643 — fenetre d'archives : le nom horodate hors fenetre est
        # ecarte, le nom sans horodatage parsable reste lu (couverture
        # conservatrice), 0 desactive tout filtrage.
        names = ["workspace-x-2026-11-03T04-00-00.md",
                 "workspace-x-2026-10-01T00-00-00.md",
                 "workspace-x-sans-date.md"]
        assert select_recent_archives(names, now, 48.0) == [
            "workspace-x-2026-11-03T04-00-00.md",
            "workspace-x-sans-date.md"]
        assert select_recent_archives(names, now, 0) == names

        # #4643 — l'identification des lectures d'archives est CELLE du read
        # vivant : machineId pour machine-*, workspace pour workspace-*.
        assert read_archive_arguments_for_key("machine-myia-x") == {
            "action": "read_archive", "type": "machine", "machineId": "myia-x",
            "maxChars": 0}
        assert read_archive_arguments_for_key("global") == {
            "action": "read_archive", "type": "global", "maxChars": 0}
        assert read_archive_arguments_for_key(
            "workspace-y", archive_file="workspace-y-2026-11-03T04-00-00.md") == {
            "action": "read_archive", "type": "workspace", "workspace": "y",
            "archiveFile": "workspace-y-2026-11-03T04-00-00.md"}

        # #4951 — le budget d'archives est un budget de TEMPS IMMOBILISE, plus
        # un plafond mural de secours. Trois passes sur le meme transport
        # injecte (aucun reseau), seul le resultat des lectures change :
        #   (A) pass saine LENTE (chaque lecture rend son contenu apres 20 ms) :
        #       rien n'est saute, aucune erreur de budget — 765 lectures a
        #       p50 1141 ms sur un siege a proxy distant ne doivent plus faire
        #       rendre exit 1 a une passe qui progresse ;
        #   (B) passe BLOQUEE (#4661 : lectures muettes de 10 s sequentielles,
        #       transposees en 20 ms) : le budget s'epuise, archives sautees,
        #       erreur nommant le budget ;
        #   (C) passe qui PROGRESSE mais dont chaque lecture est lente, sans
        #       temps immobile a opposer : le plafond mural garantit qu'elle
        #       finit, et l'erreur le nomme.
        live_envelope = json.dumps({
            "success": True,
            "data": {"intercom": {"messages": [{
                "id": "live-1", "timestamp": "2026-11-03T10:00:00Z",
                "author": {"machineId": "myia-a", "workspace": "ws"},
                "content": "[DONE] cycle normal", "tags": []}]}}})
        budget_names = [f"workspace-x-2026-11-03T04-0{i}-00.md"
                        for i in range(3)]

        def make_budget_call(muted=False):
            # #4951 x #4958 : depuis la 2e relance espacee, une lecture
            # LOGIQUE peut produire jusqu'a 3 appels physiques (essai,
            # relance, 2e relance). Les deux compteurs sont donc distincts :
            # compter les appels physiques comparait 3 appels a 3 archives et
            # faisait rougir ce selftest a la fusion des deux PR (mesure
            # po-2024 sur l'arbre fusionne). `archive_files` = lectures
            # logiques, une par cle d'archive demandee.
            calls = {"archive_files": 0, "archive_calls": 0}
            seen = set()

            def budget_fake_call(arguments, url, bearer, timeout=10.0,
                                 client="x", return_rejected_text=False,
                                 telemetry=None):
                action = arguments.get("action")
                if action == "list":
                    return {"content": [{"type": "text", "text": json.dumps(
                        {"success": True,
                         "dashboards": [{"key": "workspace-x"}]})}]}
                if action == "read":
                    return {"content": [{"type": "text",
                                         "text": live_envelope}]}
                if "archiveFile" not in arguments:
                    return {"content": [{"type": "text", "text": json.dumps(
                        {"success": True, "archives": budget_names})}]}
                time.sleep(0.02)  # duree reelle de la lecture
                calls["archive_calls"] += 1
                ident = (arguments.get("type"), arguments.get("workspace"),
                         arguments.get("machineId"),
                         arguments.get("archiveFile"))
                if ident not in seen:
                    seen.add(ident)
                    calls["archive_files"] += 1
                if muted:
                    return None
                return {"content": [{"type": "text", "text": json.dumps({
                    "success": True, "archiveData": {"messages": []}})}]}
            return budget_fake_call, calls

        saved_transport = _load_transport
        # #4958 : la pause de la 2e relance vaut 30 s en production. Le
        # selftest l'annule pour rester rapide, sans annuler la 3e TENTATIVE —
        # c'est elle que le budget #4951 doit charger.
        saved_second_retry_pause = STORE_SECOND_RETRY_PAUSE_S
        try:
            globals()["STORE_SECOND_RETRY_PAUSE_S"] = 0.0
            # (A) saine et lente : RIEN n'est saute malgre le budget minuscule.
            healthy_call, healthy_calls = make_budget_call()
            # Injecte la FABRIQUE (load_entries_from_store appelle
            # `_load_transport()` pour obtenir `call`), pas la fonction.
            globals()["_load_transport"] = lambda: healthy_call
            budget_entries, budget_errors, _ = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS,
                archive_window_hours=48.0, archive_time_budget=0.01,
                archive_hard_ceiling=0)
            assert (len(budget_entries) == 1
                    and budget_entries[0]["body"] == "[DONE] cycle normal"), \
                budget_entries
            assert healthy_calls["archive_files"] == len(budget_names), \
                healthy_calls
            assert not any("budget d'archives" in err
                           for err in budget_errors), budget_errors

            # (B) bloquee : le temps immobile epuise le budget.
            muted_call, muted_calls = make_budget_call(muted=True)
            globals()["_load_transport"] = lambda: muted_call
            muted_entries, muted_errors, _ = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS,
                archive_window_hours=48.0, archive_time_budget=0.01,
                archive_hard_ceiling=0)
            assert (len(muted_entries) == 1
                    and muted_entries[0]["body"] == "[DONE] cycle normal"), \
                muted_entries
            assert any("budget d'archives" in err for err in muted_errors), \
                muted_errors
            assert muted_calls["archive_files"] < len(budget_names), \
                muted_calls
            # ...et la lecture muette est passee par les TROIS essais : sans
            # cette assertion, le selftest ne dirait rien de #4958 et la
            # charge du 3e essai pourrait disparaitre sans temoin.
            assert muted_calls["archive_calls"] == \
                3 * muted_calls["archive_files"], muted_calls

            # (C) lente qui progresse : le plafond mural la termine.
            ceiling_call, ceiling_calls = make_budget_call()
            globals()["_load_transport"] = lambda: ceiling_call
            _c_entries, ceiling_errors, _ = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS,
                archive_window_hours=48.0, archive_time_budget=0,
                archive_hard_ceiling=0.01)
            assert any("plafond mural" in err for err in ceiling_errors), \
                ceiling_errors
            assert ceiling_calls["archive_files"] < len(budget_names), \
                ceiling_calls
        finally:
            globals()["STORE_SECOND_RETRY_PAUSE_S"] = saved_second_retry_pause
            globals()["_load_transport"] = saved_transport

        # #4643 (c.6823202164) -> #4796 — rejet serveur isError VERBATIM,
        # texte rendu par le transport (opt-in return_rejected_text) au
        # PREMIER appel — deterministe (7 ms mesures post-gel), la relance
        # relirait le meme rejet. Depuis #4796, une archive FRAICHE (dans la
        # fenetre de 48 h) rejetee « frontmatter manquant » vaut LECTURE
        # PARTIELLE (erreur d'instrument) : depuis un siege, le vide ne
        # prouve pas la coque. Entrees vivantes intactes, AUCUNE relance.
        _spec = importlib.util.spec_from_file_location(
            "detect_approval_stalls_selftest",
            Path(__file__).resolve().parent / "detect-approval-stalls.py")
        transport_module = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(transport_module)
        VERBATIM_HUSK_ENVELOPE = {
            "_meta": {"durationMs": 7, "toolName": "roosync_dashboard"},
            "content": [{"type": "text", "text":
                         "Error: Format archive invalide: frontmatter "
                         "manquant dans G:\\Mon Drive\\RooSync\\dashboards\\"
                         "archives\\workspace-x-2026-11-03T04-00-00.md"}],
            "isError": True,
        }
        # Le helper du transport rend bien le texte de l'enveloppe verbatim :
        # le selftest exerce la VRAIE extraction, pas une forme reinventee.
        verbatim_husk_text = transport_module.rejected_text_from_result(
            VERBATIM_HUSK_ENVELOPE)
        assert verbatim_husk_text is not None and \
            ARCHIVE_HUSK_SIGNATURE in verbatim_husk_text.lower(), \
            verbatim_husk_text
        husk_reads = []

        def husk_fake_call(arguments, url, bearer, timeout=10.0, client="x",
                           return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                return {"content": [{"type": "text", "text": live_envelope}]}
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
            husk_reads.append((timeout, return_rejected_text))
            # Contrat transport #4643 : avec l'opt-in, un rejet isError rend
            # son TEXTE (str) — la forme exacte que le serveur produit.
            return verbatim_husk_text

        try:
            globals()["_load_transport"] = lambda: husk_fake_call
            husk_entries, husk_errors, husk_keys = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        # #4796 : l'archive (04:00, dans la fenetre de 48 h) est FRAICHE —
        # son rejet « frontmatter manquant » vaut lecture partielle, pas une
        # coque prouvee : UNE erreur d'instrument nommant le fichier, les
        # entrees vivantes restant intactes.
        assert husk_keys == ["workspace-x"], husk_keys
        assert (len(husk_errors) == 1
                and "mesure partielle" in husk_errors[0]
                and "workspace-x-2026-11-03T04-00-00.md" in husk_errors[0]), \
            husk_errors
        assert (len(husk_entries) == 1
                and husk_entries[0]["body"] == "[DONE] cycle normal"), \
            husk_entries
        # UN SEUL appel, avec l'opt-in — le rejet deterministe ne se relance
        # PAS (mesure ai-01 : 7 ms, la relance relirait le meme rejet).
        assert husk_reads == [(1.0, True)], husk_reads

        # c.458 (po-2024, 26/11) — nom servi par le listing, fichier ABSENT du
        # miroir du siege. Le serveur rend success:false + `message` « Archive
        # '<nom>' introuvable » (branche ENOENT, PAS un isError). Avant :
        # `error` seul etait lu -> « sans motif », classe imputee a
        # l'enveloppe inexploitable. Attendu : UNE erreur d'instrument nommant
        # le fichier, disant « transport non en cause », les entrees vivantes
        # intactes, et AUCUNE relance (deterministe : le fichier n'existe pas).
        absent_reads = []

        def absent_fake_call(arguments, url, bearer, timeout=10.0, client="x",
                             return_rejected_text=False, telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                return {"content": [{"type": "text", "text": live_envelope}]}
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
            absent_reads.append(arguments["archiveFile"])
            # Forme EXACTE de dashboard.ts (handleReadArchive, ENOENT).
            return {"content": [{"type": "text", "text": json.dumps({
                "success": False, "action": "read_archive", "key": "workspace-x",
                "type": "workspace",
                "message": f"Archive '{arguments['archiveFile']}' introuvable"})}]}

        try:
            globals()["_load_transport"] = lambda: absent_fake_call
            absent_entries, absent_errors, absent_keys = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        assert absent_keys == ["workspace-x"], absent_keys
        assert len(absent_errors) == 1, absent_errors
        assert ("ABSENTE du miroir" in absent_errors[0]
                and "transport non en cause" in absent_errors[0]
                and "workspace-x-2026-11-03T04-00-00.md" in absent_errors[0]
                and "mesure partielle" in absent_errors[0]), absent_errors
        # Le motif du serveur SURVIT (regression : « sans motif »).
        assert "sans motif" not in absent_errors[0], absent_errors
        assert "frontmatter" not in absent_errors[0], absent_errors
        assert (len(absent_entries) == 1
                and absent_entries[0]["body"] == "[DONE] cycle normal"), \
            absent_entries
        assert absent_reads == ["workspace-x-2026-11-03T04-00-00.md"], \
            absent_reads

        # #4981 (ai-01, 28/11) — fichier PRESENT sur le miroir du serveur,
        # contenu non servi (stat ok, lecture ENOENT). Le serveur garde la tete
        # « introuvable » et ajoute sa note (jsboige-mcp-servers#1983) : le
        # diagnostic dit ILLISIBLE, jamais ABSENTE ; meme verdict partiel.
        unreadable_reads = []

        def unreadable_fake_call(arguments, url, bearer, timeout=10.0,
                                 client="x", return_rejected_text=False,
                                 telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                return {"content": [{"type": "text", "text": live_envelope}]}
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
            unreadable_reads.append(arguments["archiveFile"])
            # Forme EXACTE de dashboard.ts apres jsboige-mcp-servers#1983.
            return {"content": [{"type": "text", "text": json.dumps({
                "success": False, "action": "read_archive", "key": "workspace-x",
                "type": "workspace", "localFile": "unreadable",
                "message": (f"Archive '{arguments['archiveFile']}' introuvable"
                            " [fichier listé mais illisible sur ce siège : "
                            "stat ok, lecture ENOENT — contenu non servi par "
                            "le client de synchronisation, pas une absence]")})}]}

        try:
            globals()["_load_transport"] = lambda: unreadable_fake_call
            unreadable_entries, unreadable_errors, unreadable_keys = \
                load_entries_from_store(None, "bearer", timeout=1.0, now=now,
                                        window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        assert unreadable_keys == ["workspace-x"], unreadable_keys
        assert len(unreadable_errors) == 1, unreadable_errors
        assert ("ILLISIBLE sur le miroir du serveur" in unreadable_errors[0]
                and "pas une absence" in unreadable_errors[0]
                and "ABSENTE" not in unreadable_errors[0]
                and "mesure partielle" in unreadable_errors[0]
                and "workspace-x-2026-11-03T04-00-00.md"
                in unreadable_errors[0]), unreadable_errors
        assert (len(unreadable_entries) == 1
                and unreadable_entries[0]["body"] == "[DONE] cycle normal"), \
            unreadable_entries
        assert unreadable_reads == ["workspace-x-2026-11-03T04-00-00.md"], \
            unreadable_reads

        # #4981 (web1, 29/11) — « introuvable » portant une FENÊTRE PARTIELLE :
        # le fichier manque au miroir ET PG s'est tu sur cette lecture. Le
        # serveur sert deja depuis PG un lot qui manque au miroir
        # (readArchiveFromPg) ; cette reponse dit qu'il n'a pas pu finir de le
        # regarder — l'absence n'est pas etablie. Mesure web1 29/11 : exit 1
        # vers 01:18Z sur cette reponse, la meme archive servie par PG a
        # 01:39Z, passe complete au cycle suivant.
        # Attendu : UNE relance bornee — servie a la relance -> aucune erreur ;
        # muet encore -> erreur « NON LUE », jamais « ABSENTE » ; verdict
        # inchange (lecture partielle).
        def pg_gap_fake_call(served_on_retry, note):
            reads = []

            def call(arguments, url, bearer, timeout=10.0, client="x",
                     return_rejected_text=False, telemetry=None):
                action = arguments.get("action")
                if action == "list":
                    return {"content": [{"type": "text", "text": json.dumps(
                        {"success": True,
                         "dashboards": [{"key": "workspace-x"}]})}]}
                if action == "read":
                    return {"content": [{"type": "text", "text": live_envelope}]}
                if "archiveFile" not in arguments:
                    return {"content": [{"type": "text", "text": json.dumps(
                        {"success": True,
                         "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
                reads.append(arguments["archiveFile"])
                if served_on_retry and len(reads) == 2:
                    # Forme EXACTE de dashboard.ts : le lot servi depuis PG.
                    return {"content": [{"type": "text", "text": json.dumps({
                        "success": True, "action": "read_archive",
                        "key": "workspace-x", "type": "workspace",
                        "pgArchiveWindow": "complete",
                        "archiveData": {"messages": [{
                            "id": "g-1", "timestamp": "2026-11-03T03:00:00Z",
                            "author": {"machineId": "myia-a", "workspace": "ws"},
                            "content": "[REPAIRED] servi par PG", "tags": []}]},
                        "message": "Archive lue depuis PG (1 messages)"})}]}
                # Forme EXACTE de dashboard.ts (handleReadArchive, ENOENT, PG muet).
                return {"content": [{"type": "text", "text": json.dumps({
                    "success": False, "action": "read_archive",
                    "key": "workspace-x", "type": "workspace",
                    "message": (f"Archive '{arguments['archiveFile']}' "
                                f"introuvable" + note)})}]}

            return call, reads

        def pg_gap_pass(served_on_retry, note):
            call, reads = pg_gap_fake_call(served_on_retry, note)
            try:
                globals()["_load_transport"] = lambda: call
                return (*load_entries_from_store(
                    None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS),
                    reads)
            finally:
                globals()["_load_transport"] = saved_transport

        PG_GAP_NOTE = (" [FENÊTRE PARTIELLE : le store PG n'a pas répondu "
                       "à temps — seuls les fichiers locaux sont listés]")
        pg_name = "workspace-x-2026-11-03T04-00-00.md"

        pg_entries, pg_errors, pg_keys, pg_reads = pg_gap_pass(
            served_on_retry=True, note=PG_GAP_NOTE)
        assert pg_keys == ["workspace-x"], pg_keys
        assert pg_errors == [], pg_errors
        assert [e["body"] for e in pg_entries] == [
            "[DONE] cycle normal", "[REPAIRED] servi par PG"], pg_entries
        # Bornee : UNE relance, pas plus.
        assert pg_reads == [pg_name, pg_name], pg_reads

        pg_entries, pg_errors, pg_keys, pg_reads = pg_gap_pass(
            served_on_retry=False, note=PG_GAP_NOTE)
        assert pg_keys == ["workspace-x"], pg_keys
        assert len(pg_errors) == 1, pg_errors
        assert ("archive NON LUE" in pg_errors[0]
                and "fenetre PG partielle" in pg_errors[0]
                and "relance bornee : sans succes" in pg_errors[0]
                and "mesure partielle" in pg_errors[0]
                and pg_name in pg_errors[0]
                # Jamais la classe c.458 : l'absence n'a pas ete etablie.
                and "ABSENTE" not in pg_errors[0]
                and "transport non en cause" not in pg_errors[0]), pg_errors
        assert pg_reads == [pg_name, pg_name], pg_reads
        assert [e["body"] for e in pg_entries] == ["[DONE] cycle normal"], \
            pg_entries

        # « FENÊTRE LOCALE » : le siege n'a pas de capacite PG — relancer ne
        # peut rien changer. Classement c.458 conserve, AUCUNE relance.
        pg_entries, pg_errors, pg_keys, pg_reads = pg_gap_pass(
            served_on_retry=False,
            note=(" [FENÊTRE LOCALE : ce siège n'a pas de capacité PG — "
                  "seuls ses fichiers locaux sont listés]"))
        assert len(pg_errors) == 1, pg_errors
        assert ("ABSENTE du miroir" in pg_errors[0]
                and "NON LUE" not in pg_errors[0]), pg_errors
        assert pg_reads == [pg_name], pg_reads

        # #4954 (ai-01, 27/11) — le jumeau ACTIF du cas precedent. `handleRead`
        # porte le motif de ses enveloppes d'echec dans `message` et ne remplit
        # jamais `error` : la branche vivante ne lisait que `error`, donc tout
        # echec de lecture d'un dashboard actif s'affichait « sans motif » et
        # la seule preuve disponible etait jetee. Le motif doit survivre, la
        # classe d'erreur et le statut de mesure ne doivent pas bouger, et une
        # enveloppe deterministe ne se relance pas.
        active_reads = []
        ACTIVE_FAIL_REASON = (
            "Dashboard 'workspace-x' introuvable : PostgreSQL n'a pas servi "
            "cette cle et le magasin partage est injoignable.")

        def active_fail_fake_call(arguments, url, bearer, timeout=10.0,
                                  client="x", return_rejected_text=False,
                                  telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            active_reads.append(return_rejected_text)
            # Forme EXACTE de dashboard.ts (handleRead, magasin injoignable).
            return {"content": [{"type": "text", "text": json.dumps({
                "success": False, "action": "read", "key": "workspace-x",
                "type": "workspace",
                "message": ACTIVE_FAIL_REASON})}]}

        try:
            globals()["_load_transport"] = lambda: active_fail_fake_call
            active_entries, active_errors, active_keys = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        assert active_keys == ["workspace-x"], active_keys
        assert active_entries == [], active_entries
        assert len(active_errors) == 1, active_errors
        # La classe d'erreur ne change pas : enveloppe store inexploitable,
        # mesure partielle -- aucune conclusion (§ critere 4 de l'issue).
        assert "enveloppe store inexploitable" in active_errors[0], active_errors
        # Le motif du serveur SURVIT (regression : « sans motif »).
        assert "magasin partage est injoignable" in active_errors[0], \
            active_errors
        assert "sans motif" not in active_errors[0], active_errors
        # Enveloppe deterministe : relancer relirait le meme echec (hors
        # perimetre #4954 -- la relance muette ne couvre que `None`).
        assert active_reads == [False], active_reads

        # #4643 — tout AUTRE rejet isError reste une erreur d'instrument :
        # pas la signature coque -> « rejet serveur » dans les erreurs.
        def other_reject_fake_call(arguments, url, bearer, timeout=10.0,
                                   client="x", return_rejected_text=False,
                                   telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                return {"content": [{"type": "text", "text": live_envelope}]}
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
            return "Error: something else entirely (EACCES)"

        try:
            globals()["_load_transport"] = lambda: other_reject_fake_call
            _o_entries, other_errors, _o_keys = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        assert len(other_errors) == 1 and "rejet serveur" in other_errors[0], \
            other_errors

        # #4643 — timeout client sporadique sur archive SAINE : la relance
        # sert le contenu, l'entree archivee est vue (ici : [REPAIRED]).
        recover_reads = []

        def recover_fake_call(arguments, url, bearer, timeout=10.0,
                              client="x", return_rejected_text=False,
                              telemetry=None):
            action = arguments.get("action")
            if action == "list":
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "dashboards": [{"key": "workspace-x"}]})}]}
            if action == "read":
                return {"content": [{"type": "text", "text": live_envelope}]}
            if "archiveFile" not in arguments:
                return {"content": [{"type": "text", "text": json.dumps(
                    {"success": True,
                     "archives": ["workspace-x-2026-11-03T04-00-00.md"]})}]}
            recover_reads.append(timeout)
            if len(recover_reads) == 1:
                return None  # timeout client sporadique
            return {"content": [{"type": "text", "text": json.dumps({
                "success": True,
                "archiveData": {"messages": [{
                    "id": "r-1", "timestamp": "2026-11-03T03:00:00Z",
                    "author": {"machineId": "myia-a", "workspace": "ws"},
                    "content": "[REPAIRED] tout est revenu", "tags": []}]}})}]}

        try:
            globals()["_load_transport"] = lambda: recover_fake_call
            recover_entries, recover_errors, _ = load_entries_from_store(
                None, "bearer", timeout=1.0, now=now, window_hours=DEFAULT_CYCLES * DEFAULT_CYCLE_HOURS)
        finally:
            globals()["_load_transport"] = saved_transport
        assert recover_errors == [], recover_errors
        repaired = [e for e in recover_entries if is_repaired(e)]
        assert len(repaired) == 1, recover_entries
        # #4951 : le defaut du budget couvre le TEMPS IMMOBILISE de la passe
        # bloquee de #4661 (68 timeouts read_archive de 10 s = 680 s) ; il ne
        # mesure plus la duree totale, donc il n'a plus a couvrir une passe
        # saine (765 lectures a p50 1141 ms = 873 s le 27/11) — c'est la
        # lecture qui rend du contenu qui ne consomme rien.
        assert DEFAULT_ARCHIVE_TIME_BUDGET_S >= 669.0
        # Le plafond mural doit couvrir le pire cas mesure d'un siege a proxy
        # distant quand TOUTES les lectures tombent au p95 (765 x 1844 ms =
        # 1411 s), sinon il rejouerait le defaut #4951 sous un autre nom.
        assert DEFAULT_ARCHIVE_HARD_CEILING_S >= 2 * 1411.0

    print("selftest OK: [DEGRADED] ouvert/depasse/repare, [DONE] ne ferme rien, "
          "forme voisine ignoree, echeance derivee du poste, erreur d'instrument "
          "non confondue avec 'rien a signaler', idempotence quotidienne, "
          "mentions en prose ignorees (posts reels du 03/11), declaration par "
          "[tags:] seule, sonnerie sans effet sur sa propre alarme et sans "
          "token de declaration ; #4643 : crossPost dedoublonne sur (lane, poste), "
          "enveloppe archive archiveData parsee et fail-closed, listing "
          "d'archives None != [], fenetre 48 h par le nom, identification "
          "d'archive = celle du read vivant, rejet husk isError (enveloppe "
          "verbatim) classee lecture partielle sans relance (#4796), autre "
          "rejet isError = erreur, "
          "timeout client sporadique recouvre par la relance ; #4661 -> #4951 : "
          "budget d'archives = temps IMMOBILISE (pass saine lente : rien de "
          "saute ; pass muette : saut signale, appels bornes) + plafond mural "
          "de secours, entrees vivantes intactes ; #4730 : defaut connu de "
          "l'hote classe A-PART (compte par classe dans l'en-tete de la "
          "sonnerie depuis #5041, verdict explicite, "
          "idempotence sur le lot reparable, statut et sortie inchanges) ; "
          "#4729 : panne du lecteur de l'organe (exit 1) rangee a part -- "
          "compteur principal = dette de service, remede siege --env-file "
          "nomme dans la sonnerie, mutant sans classification rouge ; "
          "c.458 : nom liste / fichier absent du miroir classe A-PART "
          "(motif du serveur conserve, 'transport non en cause', aucune "
          "relance, lecture partielle inchangee) ; #4981 (web1) : « introuvable » "
          "portant une fenetre PG partielle (PG muet sur cette lecture) "
          "relance UNE fois — servie -> lue ; muet encore -> NON LUE, jamais "
          "ABSENTE ; siege sans capacite PG : classement c.458, sans relance.")


# ---------------------------------------------------------------------------
# #5019 — garde mono-observateur par SIEGE.
#
# Mesure 30/11 (po-2023) : quatre passes du meme siege vivaient en meme temps
# sur le meme magasin partage — travail fait quatre fois, charge x4, et jusqu'a
# quatre verdicts differents a la meme minute dont aucun ne faisait foi. La
# regle « une condition asynchrone a UN seul observateur » existait, le
# mecanisme manquait : le seul garde vivait dans le scratch prive d'une lane,
# donc ne se transmettait pas et ne connaissait pas le porteur.
#
# Le verrou vit ICI, dans l'organe versionne et teste, pas dans un lanceur
# hors depot :
#   - un fichier par SIEGE (pas par session) sous ~/.roo-state-manager/locks/,
#     surchargeable par $ORGAN_LOCK_DIR ;
#   - une passe qui en trouve une autre sort avec le code 4 (busy), JAMAIS
#     confondu avec 0/2/3/1, et imprime qui tient le verrou (pid, siege,
#     debut, age, --ring, interpreteur) — une trace lisible ;
#   - le bail expire (defaut 7200 s = 2 h : au-dessus du plafond mural de la
#     passe d'archives, 3600 s, et sous un cycle de 12 h) : un porteur
#     qui meurt en cours de passe ne rend pas l'echeance muette au-dela d'un
#     cycle, et une passe lente mais vivante n'est pas volee en vol ;
#   - un porteur du MEME siege dont le PID n'existe plus est perime tout de
#     suite, sans attendre le bail (un TerminateProcess saute le `finally`) ;
#     PID illisible ou acces refuse = inconnu, on retombe sur le bail.
#   - le vol d'un verrou perime passe par os.replace, puis le jeton deplace
#     est relu : s'il differe du jeton observe, c'est le verrou FRAIS d'un
#     autre voleur, remis en place sans ecraser (os.link) et la passe sort
#     busy (suivi #5021). Fenetre residuelle : une troisieme passe qui pose son
#     verrou pendant les quelques microsecondes de la remise ; elle est
#     signalee (`steal_race: lost`), jamais silencieuse ;
#   - la liberation ne supprime que SON verrou (jeton), jamais celui d'un vol ;
#     un refus de suppression (Windows) se retente puis se dit sur stderr.
#
# Le rejeu (--dashboard-file), --selftest et -h/--help ne prennent pas le
# verrou : ils ne lisent pas le magasin partage ; une aide ne mesure rien
# (#5258). $ORGAN_LOCK=0 ou --no-lock le desactivent.
LOCK_EXIT_BUSY = 4
DEFAULT_LOCK_LEASE_S = 7200.0
ORGAN_LOCK_DIR_POINTER = "ORGAN_LOCK_DIR"
ORGAN_LOCK_DISABLE = "ORGAN_LOCK"


def lock_enabled():
    value = (os.environ.get(ORGAN_LOCK_DISABLE) or "").strip().lower()
    return value not in ("0", "false", "no", "off")


def _seat_id():
    return (os.environ.get("COMPUTERNAME")
            or os.environ.get("HOSTNAME")
            or "seat").strip() or "seat"


def seat_lock_dir():
    override = os.environ.get(ORGAN_LOCK_DIR_POINTER)
    if override:
        return Path(override)
    return Path.home() / ".roo-state-manager" / "locks"


def _seat_slug(seat=None):
    seat = seat or _seat_id()
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", seat).strip("_") or "seat"


def seat_lock_path(seat=None):
    return seat_lock_dir() / f"check-degraded-escalations.{_seat_slug(seat)}.lock"


def seat_pass_path(seat=None):
    """Le resultat de la derniere passe COMPLETE du siege, a cote de son verrou (#5232 seat-pass)."""
    return seat_lock_dir() / f"check-degraded-escalations.{_seat_slug(seat)}.last-pass.json"


def _utc_iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")


def read_seat_lock(path):
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _pid_alive(pid):
    """True/False si le processus `pid` de CE siege vit ; None si on ne sait pas.

    Un porteur tue par TerminateProcess (timeout d'un lanceur Windows) ne
    passe jamais par le `finally` de `run_cli` : son verrou survivait jusqu'a
    la fin du bail, 2 h, et chaque passe du siege sortait en 4 sans rien
    mesurer (ai-01, 30/11 17:04Z, porteur mort constate a 18:24Z). Un PID
    recycle repond « vivant » : on retombe alors sur le bail, jamais l'inverse.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
        except ImportError:
            return None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                         wintypes.DWORD]
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                                ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        process_query_limited_information = 0x1000
        handle = kernel32.OpenProcess(process_query_limited_information,
                                      False, pid)
        if not handle:
            # 87 = ERROR_INVALID_PARAMETER : aucun processus de ce PID. Tout
            # autre refus (acces) ne prouve pas la mort.
            return False if ctypes.get_last_error() == 87 else None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def _holder_is_dead(holder):
    """Un porteur de CE siege dont le processus n'existe plus."""
    if not holder or holder.get("seat") != _seat_id():
        return False
    return _pid_alive(holder.get("pid")) is False


def _lock_age_s(path, holder, now_epoch):
    stamp = None
    if holder and isinstance(holder.get("started_epoch"), (int, float)):
        stamp = float(holder["started_epoch"])
    if stamp is None:
        try:
            stamp = Path(path).stat().st_mtime
        except OSError:
            return None
    return max(0.0, now_epoch - stamp)


def acquire_seat_lock(path, *, ring, lease_s, wait_s=0.0,
                      now_epoch=None, sleep=time.sleep, clock=time.monotonic):
    """Acquiert le verrou du siege ; rend (jeton|None, statut).

    jeton non-None : cette passe le tient, `release_seat_lock` le rendra.
    jeton None + statut["state"] == "busy" : une passe fraiche le tient.
    jeton None + statut["state"] == "unavailable" : pas de repertoire de
    verrou — la passe continue en fail-open, mais le DIT (jamais un faux
    « verrouille »).
    """
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, {"state": "unavailable", "error": str(exc),
                      "path": str(path)}
    deadline = clock() + max(0.0, wait_s)
    while True:
        ref = time.time() if now_epoch is None else now_epoch
        token = uuid.uuid4().hex
        payload = {
            "token": token,
            "pid": os.getpid(),
            "seat": _seat_id(),
            "started_at": _utc_iso(ref),
            "started_epoch": ref,
            "ring": bool(ring),
            "interpreter": sys.executable,
            "script": Path(__file__).name,
        }
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            holder = read_seat_lock(path)
            age = _lock_age_s(path, holder, ref)
            # Un fichier vide (create sans write, crash immediat) ou illisible
            # n'est perime qu'apres une petite grace : l'ecriture dure des
            # microsecondes, une lecture concurrente peut la surprendre.
            grace = min(lease_s, 30.0)
            stale = (age is None or age > (lease_s if holder else grace)
                     or _holder_is_dead(holder))
            if stale:
                tomb = path.with_name(path.name + f".stale.{os.getpid()}")
                try:
                    os.replace(str(path), str(tomb))
                except FileNotFoundError:
                    continue  # un autre voleur a gagne : on retente
                except OSError as exc:
                    # Verrou perime mais non chassable (fichier tenu ouvert par
                    # un autre process) : ne pas boucler a vide, dire busy.
                    return None, {"state": "busy", "holder": holder,
                                  "age_s": age, "path": str(path),
                                  "stale_unremovable": str(exc)}
                # Suivi #5021 (reserve 1) : entre la lecture du verrou perime
                # et os.replace, un autre voleur a pu chasser ce meme verrou et
                # en poser un FRAIS — c'est alors celui-la qu'on vient de
                # deplacer. Le jeton deplace tranche : s'il differe du jeton
                # observe, on remet le verrou frais en place sans rien ecraser
                # et on sort busy, au lieu de devenir un second porteur.
                moved = read_seat_lock(tomb)
                observed_token = holder.get("token") if holder else None
                moved_token = moved.get("token") if moved else None
                if moved_token != observed_token:
                    restored = _restore_moved_lock(tomb, path)
                    return None, {"state": "busy", "holder": moved,
                                  "age_s": _lock_age_s(path, moved, ref),
                                  "path": str(path),
                                  "steal_race": ("restored" if restored
                                                 else "lost")}
                try:
                    tomb.unlink()
                except OSError:
                    pass
                continue
            if wait_s > 0.0 and clock() < deadline:
                sleep(min(0.5, max(0.0, deadline - clock())))
                continue
            return None, {"state": "busy", "holder": holder, "age_s": age,
                          "path": str(path)}
        write_error = None
        try:
            os.write(fd, json.dumps(payload).encode("utf-8"))
        except OSError as exc:
            write_error = exc
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        if write_error is not None:
            try:
                path.unlink()
            except OSError:
                pass
            return None, {"state": "unavailable", "error": str(write_error),
                          "path": str(path)}
        return token, dict(payload, state="acquired", path=str(path))


def _restore_moved_lock(tomb, path):
    """Remet en place un verrou frais deplace par erreur ; rend True si remis.

    `os.link` echoue si `path` existe : la remise n'ecrase jamais un verrou
    pose entre-temps par une troisieme passe. Sans lien dur, la copie est
    recreee par creation exclusive (O_CREAT | O_EXCL), qui echoue de meme si
    la place est prise : aucune branche ne remplace un verrou existant
    (revues po-2023 et web1 de #5036). Si la remise echoue, le verrou
    deplace est retire (son porteur ne le retrouvera pas, sa liberation par
    jeton n'effacera rien d'autre) et l'appelant le signale.
    """
    restored = False
    try:
        os.link(str(tomb), str(path))
        restored = True
    except FileExistsError:
        restored = False
    except (OSError, AttributeError, NotImplementedError):
        restored = _recreate_lock_exclusively(tomb, path)
    try:
        tomb.unlink()
    except OSError:
        pass
    return restored


def _recreate_lock_exclusively(tomb, path):
    """Recopie `tomb` vers `path` seulement si `path` n'existe pas ; rend True si fait."""
    try:
        data = tomb.read_bytes()
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except OSError:
        return False
    written = False
    try:
        os.write(fd, data)
        written = True
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    if not written:
        try:
            path.unlink()
        except OSError:
            pass
    return written


def release_seat_lock(path, token, *, attempts=5, delay_s=0.2,
                      sleep=time.sleep):
    """Libere SON verrou (jeton) ; rend True si plus rien n'est a liberer.

    Suivi #5021 (reserve 2) : sous Windows, un fichier tenu ouvert par une
    lecture concurrente refuse sa suppression. Un `except OSError: pass`
    laissait alors en place un verrou d'apparence fraiche, et chaque passe du
    siege rendait 4 jusqu'a la fin du bail, sans aucune trace. Le refus se
    retente brievement, puis se DIT sur stderr.
    """
    path = Path(path)
    last = None
    attempts = max(1, int(attempts))
    for attempt in range(attempts):
        holder = read_seat_lock(path)
        if holder is None:
            if not path.exists():
                return True
            last = "verrou present mais illisible"
        elif holder.get("token") != token:
            return True  # vole ou remplace : ce n'est plus le notre
        else:
            try:
                path.unlink()
                return True
            except FileNotFoundError:
                return True
            except OSError as exc:
                last = exc
        if attempt + 1 < attempts:
            sleep(delay_s)
    print(f"WARNING: verrou de siege peut-etre NON libere (#5019) — {last} ; "
          f"les passes de ce siege sortiront {LOCK_EXIT_BUSY} jusqu'a "
          f"l'expiration du bail ({path})", file=sys.stderr)
    return False


def _format_lock_holder(holder, age_s):
    if not holder:
        return (f"verrou illisible (age {age_s:.0f} s)" if age_s is not None
                else "verrou illisible")
    try:
        age = f"{float(age_s):.0f} s"
    except (TypeError, ValueError):
        age = "?"
    return (f"pid {holder.get('pid')} siege {holder.get('seat')} depuis "
            f"{holder.get('started_at')} (age {age})"
            f"{', --ring' if holder.get('ring') else ', sans --ring'}"
            f", {holder.get('interpreter')}")


# ---------------------------------------------------------------------------
# #5232 (volet seat-pass) — une seule passe COMPLETE par siege et par 24 h.
#
# Proposition myia-ai-01:claudish du 29/12 00:41Z : dix lanes d'un meme siege
# refaisaient la meme lecture du magasin a chaque cycle, et la sonnerie
# pouvait partir deux fois sous deux noms d'auteur. L'organe retient donc,
# A COTE de son verrou de siege, le resultat de la derniere passe complete
# (magasin PG, aucun filtre --lane, aucune erreur) :
#   - une passe demandee moins de 24 h apres rend le resultat stocke, avec
#     l'heure de sa mesure, la lane qui l'a faite et le code de sortie de CE
#     resultat — sans lire le magasin et sans prendre le verrou ; en-tete,
#     pied de sortie et ligne stderr le DISENT : un resultat en memoire ne
#     doit jamais passer pour une mesure du moment ;
#   - `--force` fait une passe neuve (coordinateur, ou apres une reparation) ;
#   - une passe filtree (`--lane`), un rejeu (`--dashboard-file`, `--now`) ou
#     une passe qui n'a pas lu le magasin (miroir, mesure degradee, erreurs)
#     n'est pas une passe complete : elle ne lit ni n'ecrit cette memoire ;
#   - la sonnerie (`--ring`) n'est servie par la memoire que si la passe
#     stockee l'a deja traitee (resultat posted / deduplicated / muted, ou
#     sortie differente de 2 : rien a sonner) ; sinon la passe est refaite,
#     pour que la sonnerie du jour parte une fois, signee de la lane qui a
#     fait la passe (`--author`, sinon `--lane` — jamais le repertoire courant) ;
#   - `--no-lock` / ORGAN_LOCK=0 desactivent aussi la memoire : porte de
#     sortie d'urgence de la passe, pas un second regime.
# ---------------------------------------------------------------------------
PASS_MEMO_SCHEMA = 1
PASS_MEMO_TTL_S = 24 * 3600.0
PASS_MEMO_EXITS = (0, 2, 3)
PASS_MEMO_FUTURE_TOLERANCE_S = 300.0
PASS_MEMO_RING_DONE = ("posted", "deduplicated", "muted")


def read_seat_pass(path):
    """Le resultat de passe stocke (dict) ou None — absent, illisible, altere."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def write_seat_pass(path, record):
    """Ecrit le resultat de passe, atomiquement (fichier temporaire puis os.replace).

    Rend True si ecrit ; un echec n'interrompt jamais la passe qui vient de finir —
    la passe reste valide, les lanes du siege referont simplement une passe.
    """
    path = Path(path)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(path))
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def seat_pass_usable(record, now_epoch=None):
    """Le resultat stocke est-il servable : meme siege, moins de 24 h, sortie 0/2/3."""
    if not isinstance(record, dict) or record.get("schema") != PASS_MEMO_SCHEMA:
        return False
    if record.get("seat") != _seat_id():
        return False
    if record.get("exit") not in PASS_MEMO_EXITS:
        return False
    epoch = record.get("measured_epoch")
    if isinstance(epoch, bool) or not isinstance(epoch, (int, float)):
        return False
    if (not isinstance(record.get("text"), str)
            or not isinstance(record.get("json"), dict)):
        return False
    now_epoch = time.time() if now_epoch is None else now_epoch
    age = now_epoch - float(epoch)
    return (-PASS_MEMO_FUTURE_TOLERANCE_S <= age < PASS_MEMO_TTL_S)


def _human_age(seconds):
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"il y a {seconds:.0f} s"
    if seconds < 5400:
        return f"il y a {seconds / 60:.0f} min"
    return f"il y a {seconds / 3600:.1f} h"


def seat_pass_ring_satisfied(record, want_ring):
    """La passe stockee a-t-elle deja traite la sonnerie demandee ?

    Sans `--ring`, oui. Avec `--ring` : oui si rien n'etait a sonner (sortie
    autre que 2) ou si la passe stockee a sonne (posted / deduplicated /
    muted) ; non si elle n'avait pas sonne (ou la sonnerie n'est pas partie) —
    l'appelant refait alors une passe neuve, signee.
    """
    if not want_ring:
        return True
    if record.get("exit") != 2:
        return True
    ring = record.get("ring") if isinstance(record.get("ring"), dict) else {}
    return ring.get("outcome") in PASS_MEMO_RING_DONE


def serve_stored_pass(record, *, want_ring=False, as_json=False,
                      now_epoch=None, out=None, err=None):
    """Rend le resultat stocke, signale comme une mesure ANTERIEURE (#5232 seat-pass).

    Rend le code de sortie du resultat stocke ; `None` si la sonnerie demandee
    n'y est pas deja satisfaite (l'appelant refait alors une passe neuve).
    L'heure de la mesure et la lane qui l'a faite figurent dans l'en-tete, dans
    le pied de sortie et sur stderr (et dans `memo` en JSON) : jamais presentees
    comme une lecture du moment.
    """
    if not seat_pass_ring_satisfied(record, want_ring):
        return None
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    now_epoch = time.time() if now_epoch is None else now_epoch
    exit_code = int(record.get("exit"))
    age = now_epoch - float(record.get("measured_epoch"))
    measured_at = record.get("measured_at")
    lane = record.get("lane") or "(lane non declaree)"
    ring = record.get("ring") if isinstance(record.get("ring"), dict) else {}
    note = (f"mesure du {measured_at} par {lane} ({_human_age(age)}), sortie "
            f"{exit_code} — PAS une mesure du moment ; passe neuve : --force")
    if as_json:
        payload = dict(record.get("json") or {})
        payload["memo"] = {
            "served": "stored",
            "measured_at": measured_at,
            "measured_lane": record.get("lane"),
            "seat": record.get("seat"),
            "exit": exit_code,
            "age_s": round(age, 1),
            "ring": ring,
            "note": ("resultat en memoire — " + note),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=out, flush=True)
    else:
        print(f"[organ] RESULTAT EN MEMOIRE — {note}", file=out)
        text = record.get("text") or ""
        print(text, end="" if text.endswith("\n") else "\n", file=out)
        print(f"[organ] fin — RESULTAT EN MEMOIRE, mesure du {measured_at} par "
              f"{lane}, sortie {exit_code} — pas une mesure du moment", file=out,
              flush=True)
    print(f"organ: resultat en memoire (mesure du {measured_at} par {lane}, "
          f"sortie {exit_code}) — pas une mesure du moment ; --force pour une "
          f"passe neuve", file=err)
    if want_ring:
        detail = ring.get("outcome") or "sortie differente de 2"
        print(f"ring: la sonnerie de cette passe est deja traitee (passe en "
              f"memoire : {detail}) — aucune nouvelle sonnerie", file=err)
    return exit_code


def default_measurement_options(args):
    """Ne partager que les mesures effectuees avec les parametres standards."""
    defaults = {
        "cycles": DEFAULT_CYCLES,
        "cycle_hours": DEFAULT_CYCLE_HOURS,
        "archive_window_hours": DEFAULT_ARCHIVE_WINDOW_HOURS,
        "archive_time_budget": DEFAULT_ARCHIVE_TIME_BUDGET_S,
        "archive_hard_ceiling": DEFAULT_ARCHIVE_HARD_CEILING_S,
        "second_retry_budget": STORE_SECOND_RETRY_BUDGET_S,
        "dashboard_dir": None,
    }
    return all(getattr(args, name, default) == default
               for name, default in defaults.items())


def pass_memo_eligible(args, source, degraded_source, errors, lane_target):
    """La passe en cours est-elle une passe COMPLETE du siege, a retenir (#5232 seat-pass) ?"""
    return (source == "store" and not degraded_source and not errors
            and lane_target is None and args.now is None and not args.no_lock
            and default_measurement_options(args))


def _peek_lock_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--dashboard-file", action="append", default=None)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("--ring", action="store_true")
    parser.add_argument("--no-lock", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--lane", default=None)
    parser.add_argument("--now", default=None)
    parser.add_argument("--author", default=None)
    parser.add_argument("--cycles", type=float, default=DEFAULT_CYCLES)
    parser.add_argument("--cycle-hours", type=float, default=DEFAULT_CYCLE_HOURS)
    parser.add_argument("--archive-window-hours", type=float, default=DEFAULT_ARCHIVE_WINDOW_HOURS)
    parser.add_argument("--archive-time-budget", type=float, default=DEFAULT_ARCHIVE_TIME_BUDGET_S)
    parser.add_argument("--archive-hard-ceiling", type=float, default=DEFAULT_ARCHIVE_HARD_CEILING_S)
    parser.add_argument("--second-retry-budget", type=float, default=STORE_SECOND_RETRY_BUDGET_S)
    parser.add_argument("--dashboard-dir", default=None)
    parser.add_argument("--lock-lease", type=float, default=DEFAULT_LOCK_LEASE_S)
    parser.add_argument("--lock-wait", type=float, default=0.0)
    ns, _ = parser.parse_known_args(argv)
    return ns


def run_cli(argv=None):
    """Point d'entree CLI : verrou mono-observateur par siege, puis `main`.

    Le verrou enveloppe `main` et non l'inverse : les tests appellent `main`
    directement et gardent le contrat de sortie 0/2/3/1 sans verrou ; seul le
    vrai lanceur (`python check-degraded-escalations.py …`) passe par ici.

    `-h/--help` passe avant le verrou (#5258) : `parse_args` vit dans `main`,
    donc l'aide etait derriere le verrou — un appelant qui sondait l'organe
    par `--help` lisait 4 (busy, rien mesure) au lieu de 0 (l'organe repond).
    """
    # The stored-pass and lock paths can print before main() configures streams.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    peek = _peek_lock_args(argv)
    if (peek.selftest or peek.dashboard_file or peek.no_lock
            or peek.help or not lock_enabled()):
        return main(argv)
    # #5232 (seat-pass) : la memoire du siege se lit AVANT le verrou — un
    # resultat stocke se rend sans rien mesurer, donc sans rien serialiser.
    # `--force` refait une passe ; `--lane` et `--now` ne sont pas des passes
    # completes ; un `--author` explicite mais mal forme passe par `main`, qui
    # le refuse en 1 (erreur d'instrument, jamais un repli silencieux).
    if (not peek.force and peek.lane is None and peek.now is None
            and default_measurement_options(peek)
            and (peek.author is None or parse_ring_author(peek.author))):
        record = read_seat_pass(seat_pass_path())
        if seat_pass_usable(record):
            served = serve_stored_pass(record, want_ring=peek.ring,
                                       as_json=peek.json)
            if served is not None:
                return served
    path = seat_lock_path()
    token, status = acquire_seat_lock(
        path, ring=peek.ring, lease_s=max(0.0, peek.lock_lease),
        wait_s=max(0.0, peek.lock_wait))
    state = status.get("state")
    if state == "busy":
        holder = _format_lock_holder(status.get("holder"), status.get("age_s"))
        print(f"WARNING: une autre passe de l'organe tient le verrou du siege "
              f"(#5019) — {holder} ; cette passe n'a RIEN mesure "
              f"(sortie {LOCK_EXIT_BUSY} = busy, jamais une mesure saine)",
              file=sys.stderr)
        if status.get("steal_race") == "lost":
            print("WARNING: course entre deux voleurs du verrou perime "
                  "(#5021) — le verrou frais deplace n'a pas pu etre remis "
                  "(une troisieme passe a pose le sien) ; deux passes peuvent "
                  "mesurer en meme temps sur ce cycle", file=sys.stderr)
        if peek.json:
            print(json.dumps({"lock": "busy", "exit": LOCK_EXIT_BUSY,
                              "holder": status.get("holder"),
                              "age_s": status.get("age_s")}))
        return LOCK_EXIT_BUSY
    if state == "unavailable":
        print(f"WARNING: verrou de siege indisponible (#5019) — "
              f"{status.get('error')} ; passe SANS verrou (fail-open)",
              file=sys.stderr)
        return main(argv)
    try:
        return main(argv)
    finally:
        release_seat_lock(path, token)


def main(argv=None):
    # #4672 : la console Windows et les sorties redirigees sont en cp1252 par
    # defaut, et les extraits d'escalade portent des caracteres hors cp1252
    # (fleche U+2192 mesuree sur po-2028) : `report()` levait
    # UnicodeEncodeError et le crash rendait exit 1 a la place du verdict
    # semantique 2. Meme boucle que probe-semantic-known-answer.py et
    # g6-pass-bound.py ; errors="replace" pour ne jamais echouer sur une
    # sortie exotique.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Sonde les escalades [DEGRADED] des dashboards et dit si la "
                    "sonnerie est due (#4517).")
    parser.add_argument("--dashboard-dir", default=None,
                        help="repertoire des dashboards (defaut : "
                             "$ROOSYNC_SHARED_PATH/dashboards)")
    parser.add_argument("--dashboard-file", action="append", default=None,
                        metavar="PATH", help="fichier precis (repetable) ; remplace --dashboard-dir")
    parser.add_argument("--cycles", type=float, default=DEFAULT_CYCLES,
                        help=f"nombre de cycles avant la sonnerie (defaut {DEFAULT_CYCLES})")
    parser.add_argument("--cycle-hours", type=float, default=DEFAULT_CYCLE_HOURS,
                        help=f"duree d'un cycle en heures (defaut {DEFAULT_CYCLE_HOURS:g}, "
                             "cadence des executeurs de la flotte : "
                             "deux passes par jour)")
    parser.add_argument("--archive-window-hours", type=float,
                        default=DEFAULT_ARCHIVE_WINDOW_HOURS, metavar="HOURS",
                        help=f"fenetre de lecture des archives de condensation "
                             f"(#4643 : un [REPAIRED] ou une escalade archives "
                             f"reste visible ; defaut {DEFAULT_ARCHIVE_WINDOW_HOURS:g} h, "
                             f"0 desactive)")
    parser.add_argument("--archive-time-budget", type=float,
                        default=DEFAULT_ARCHIVE_TIME_BUDGET_S, metavar="SECONDS",
                        help=f"budget de TEMPS IMMOBILISE (s) de la passe "
                             f"d'archives : seules les lectures qui ne rendent "
                             f"rien le consomment, une passe saine et lente ne "
                             f"saute rien (#4951). Au-dela, les archives "
                             f"restantes sont sautees et signalees (fenetre "
                             f"partiellement aveugle, sortie 1) ; les lectures "
                             f"vivantes continuent. Defaut "
                             f"{DEFAULT_ARCHIVE_TIME_BUDGET_S:g} s, 0 = illimite "
                             f"(#4661)")
    parser.add_argument("--second-retry-budget", type=float,
                        default=STORE_SECOND_RETRY_BUDGET_S, metavar="SECONDS",
                        help=f"budget (s) de la 2e relance espacee d'une "
                             f"lecture muette du store, global au run, pause + "
                             f"essai comptes au reel (#4958/#4961). Defaut "
                             f"{STORE_SECOND_RETRY_BUDGET_S:g} s, 0 = "
                             f"2e relance desactivee")
    parser.add_argument("--archive-hard-ceiling", type=float,
                        default=DEFAULT_ARCHIVE_HARD_CEILING_S, metavar="SECONDS",
                        help=f"plafond MURAL (s) de secours de la passe "
                             f"d'archives : garantit qu'une passe qui progresse "
                             f"mais lit lentement finit (#4951). Defaut "
                             f"{DEFAULT_ARCHIVE_HARD_CEILING_S:g} s, "
                             f"0 = pas de plafond")
    parser.add_argument("--now", default=None, metavar="ISO8601",
                        help="instant de reference (rejeu) ; defaut : maintenant")
    parser.add_argument("--json", action="store_true", help="sortie machine")
    parser.add_argument("--lane", default=None, metavar="machine:workspace",
                        help="ne montre que cette lane et ne derive le code de "
                             "sortie que d'elle (#5232) ; un nom d'espace ecrit "
                             "comme un chemin se demande par son dernier "
                             "dossier ; --json porte alors un "
                             "resume par lane de la flotte ; un nom de lane "
                             "inconnu rend une erreur d'instrument (sortie 1), "
                             "jamais un 0 ; avec --ring, ne poste jamais le "
                             "resume « a part » (il appartient a la passe de "
                             "flotte, sans --lane) ; sans l'option, rien ne "
                             "change")
    parser.add_argument("--author", default=None, metavar="machine:workspace",
                        help="lane qui a fait la passe ET qui signe la sonnerie "
                             "--ring (#5232 seat-pass) ; prise d'un ARGUMENT "
                             "EXPLICITE, jamais deduite du repertoire courant ; a "
                             "defaut, la valeur de --lane. Ex. "
                             "myia-po-2028:roo-extensions. Sans elle, la sonnerie "
                             "part sous l'estampille par defaut de l'hote et "
                             "l'organe le dit (WARNING)")
    parser.add_argument("--force", action="store_true",
                        help="refait une passe neuve meme si une passe complete du "
                             "siege date de moins de 24 h (#5232 seat-pass) ; pour "
                             "le coordinateur et apres une reparation")
    parser.add_argument("--ring", action="store_true",
                        help="poste la sonnerie ASK-USER sur le dashboard GLOBAL "
                             "(bearer : --ring-bearer, MCP_PROXY_BEARER, puis "
                             "fichier --env-file / ORGAN_ENV_FILE)")
    parser.add_argument("--ring-url", default=None,
                        help="base URL du mcp-proxy (defaut : MCP_PROXY_URL, "
                             "MCP_PROXY_BASE_URL, fichier --env-file, puis "
                             "https://mcp-tools.myia.io)")
    parser.add_argument("--ring-bearer", default=None,
                        help="bearer du mcp-proxy (defaut : MCP_PROXY_BEARER, "
                             "puis fichier --env-file ; une valeur vide "
                             "explicite = aucun bearer, sans repli)")
    parser.add_argument("--env-file", default=None, metavar="PATH",
                        help="fichier CLE=valeur lu pour MCP_PROXY_BEARER / "
                             "MCP_PROXY_BASE_URL (defaut : la variable "
                             f"{ORGAN_ENV_POINTER}, qui porte le CHEMIN du "
                             "fichier du siege — process, puis registre "
                             "HKCU\\Environment sous Windows (lecture seule, "
                             "sessions ouvertes avant la pose du pointeur) — "
                             f"puis {ORGAN_ENV_FILE} ; valeur vide = aucun "
                             "fichier, les pointeurs compris)")
    parser.add_argument("--ring-timeout", type=float, default=DEFAULT_RING_TIMEOUT_S,
                        metavar="SECONDS",
                        help="borne (s) des LECTURES du store (listing, "
                             "dashboards, archives, census) ; defaut "
                             f"{DEFAULT_RING_TIMEOUT_S:g}")
    parser.add_argument("--ring-write-timeout", type=float,
                        default=DEFAULT_RING_WRITE_TIMEOUT_S, metavar="SECONDS",
                        help="borne (s) de l'ECRITURE de la sonnerie — le seul "
                             "appel de la passe qui ecrit dans le store ; "
                             "distincte de --ring-timeout parce que l'ecriture "
                             "attend le PG derriere le proxy ; la seule "
                             "ecriture LENTE mesuree sur ce siege a dure "
                             "670 832 ms (30/10, PG de flotte mort) et a rendu — "
                             "le defaut vit au-dessus, une ecriture plus lente "
                             "reste coupee — "
                             f"defaut {DEFAULT_RING_WRITE_TIMEOUT_S:g}")
    parser.add_argument("--no-progress", action="store_true",
                        help="silence le journal de PROGRESSION sur stderr "
                             "(bandeau + une ligne par dashboard). La passe de "
                             "store est longue (des dizaines de minutes) : le "
                             "journal la rend observable. Le verdict et le "
                             "code de sortie ne changent pas.")
    # #5019 : le verrou mono-observateur est pose par `run_cli` (autour du
    # magasin partage). Ces drapeaux sont acceptes ici pour que `main`, appele
    # avec l'argv complet, ne les rejette pas ; `main` lui-meme ne verrouille
    # pas (les tests gardent le contrat 0/2/3/1).
    parser.add_argument("--lock-lease", type=float, default=DEFAULT_LOCK_LEASE_S,
                        metavar="SECONDS",
                        help=f"bail (s) du verrou par siege (#5019) ; au-dela, "
                             f"un porteur mort est chasse ; defaut "
                             f"{DEFAULT_LOCK_LEASE_S:g}")
    parser.add_argument("--lock-wait", type=float, default=0.0, metavar="SECONDS",
                        help="attente bornee (s) du verrou (#5019) ; defaut 0 = "
                             "sortir busy (4) immediatement")
    parser.add_argument("--no-lock", action="store_true",
                        help="ne pas prendre le verrou mono-observateur (#5019)")
    parser.add_argument("--selftest", action="store_true", help="fixtures locales + sortie")
    args = parser.parse_args(argv)

    # Bornes non exploitables (0, negatif, nan, inf) : clampees sur leur
    # defaut, avec un WARNING — jamais `parser.error` (exit 2 = « echeance
    # due »). Voir `usable_bound`.
    args.ring_timeout = usable_bound(args.ring_timeout, DEFAULT_RING_TIMEOUT_S,
                                     "--ring-timeout")
    args.ring_write_timeout = usable_bound(args.ring_write_timeout,
                                           DEFAULT_RING_WRITE_TIMEOUT_S,
                                           "--ring-write-timeout")
    # #5232 seat-pass : un `--author` explicite mais mal forme est une erreur
    # d'instrument — refuse AVANT toute lecture, jamais un repli silencieux
    # sur l'estampille de l'hote.
    if args.author is not None and parse_ring_author(args.author) is None:
        print("ERROR: --author invalide — attendu machine:workspace (ex. "
              "myia-po-2028:roo-extensions) ; aucune passe, aucune sonnerie",
              file=sys.stderr)
        return 1

    if args.selftest:
        selftest()
        return 0

    now = parse_ts(args.now) if args.now else datetime.now(timezone.utc)

    # #4672 : le fichier d'environnement deploye par le lanceur compagnon est
    # lu ici — la commande canonique ne demande aucun sourcing manuel.
    # #4901 : le siege peut designer son fichier par ORGAN_ENV_FILE (chemin),
    # process d'abord, registre HKCU\Environment ensuite (sessions ouvertes
    # avant la pose du pointeur).
    env_file, env_file_source = resolve_env_file(args.env_file)
    explicit = env_file_source == "pointer"
    file_values, file_warning = load_organ_env_file(env_file, explicit=explicit)
    if file_warning:
        print(f"WARNING: {file_warning} — poursuite ; sans bearer lisible, la "
              f"mesure reste fail-closed (pas de lecture store)",
              file=sys.stderr)
    args.ring_url, args.ring_bearer = resolve_proxy_config(
        args.ring_url, args.ring_bearer, file_values)

    # Journal de progression (stderr) : la passe de store est LONGUE — ~1
    # lecture par dashboard ET par archive de condensation (mesure 03/12 :
    # 870 appels en 900 s, max 5,5 s, ZERO appel au-dela de la borne de 10 s).
    # Sans journal, un garde externe borne a 150 s lisait « blocage » la ou il
    # n'y avait qu'un silence. Le verdict et le code de sortie sont
    # inchanges : c'est une ligne de plus sur stderr.
    PROGRESS.reset(enabled=not args.no_progress)

    # Chaine de sources (review #4519 point c) : rejeu explicite -> fichiers ;
    # sinon STORE PG via le meme transport que la sonnerie ; sinon repli miroir
    # G:, qui DEGRADE la mesure quand PG etait configure (les dashboards sont
    # servis par PG depuis le cut #4131 — un G: gele repond un faux « tout va
    # bien » confiant sur des donnees mortes).
    source = "replay"
    degraded_source = False
    degraded_reason = None
    census_report = None
    if args.dashboard_file:
        PROGRESS.banner(source="replay")
        paths = [Path(p) for p in args.dashboard_file]
        PROGRESS.files_read(len(paths))
        entries, errors = load_entries(paths)
    else:
        loader = _store_loader or load_entries_from_store
        read_tel = ReadTelemetry(second_retry_budget=args.second_retry_budget)
        # Le bandeau part AVANT la lecture : la passe de store dure des
        # dizaines de minutes, c'est le silence qui faisait croire a un
        # blocage (mesure 03/12 : 870 appels en 900 s, tous sous la borne).
        PROGRESS.banner(source="store",
                        archive_window_hours=args.archive_window_hours,
                        archive_time_budget=args.archive_time_budget,
                        archive_hard_ceiling=args.archive_hard_ceiling)
        store = (loader(args.ring_url, args.ring_bearer,
                        timeout=args.ring_timeout, now=now,
                        window_hours=args.cycles * args.cycle_hours,
                        archive_window_hours=args.archive_window_hours,
                        archive_time_budget=args.archive_time_budget,
                        archive_hard_ceiling=args.archive_hard_ceiling,
                        telemetry=read_tel)
                 if args.ring_bearer else None)
        if store is not None:
            source = "store"
            # #4643 : les cles lues deviennent le denominateur du rapport
            # d'erreurs (« N illisible(s) sur M ») — paths restait vide en
            # source store et le message disait « sur 0 ».
            entries, errors, store_keys = store
            paths = [f"store:{k}" for k in store_keys]
            # #5002 : le census du journal — les declarations ET reparations
            # de n'importe quel age, la ou la fenetre de 48 h s'arrete. Non
            # servi n'est JAMAIS « aucune escalade » : c'est un avertissement,
            # le verdict reste celui de la lecture.
            if census_enabled():
                census_entries, census_report = read_journal_census(
                    _load_transport(), args.ring_url, args.ring_bearer,
                    timeout=args.ring_timeout, keys=store_keys)
                entries.extend(census_entries)
                if census_report.get("instrument_error"):
                    errors.append("census: enveloppe inexploitable "
                                  f"({census_report['instrument_error']})")
            else:
                census_report = {"served": False, "disabled": True,
                                 "reason": "desactive (ORGAN_CENSUS=0)"}
        else:
            source = "mirror"
            if args.ring_bearer:
                print("WARNING: store PG injoignable — repli miroir G:, la mesure "
                      "est DEGRADEE (sortie 1 quoi qu'il lise)", file=sys.stderr)
                degraded_source = True
                degraded_reason = ("source = miroir G: alors que PG est configure "
                                   "(store injoignable) — mesure incomplete, "
                                   "codes 0/2/3 non fiables")
            elif not args.dashboard_dir:
                # #4650 : sans bearer, le miroir IMPLICITE n'est plus ecrit
                # depuis #4131 (`gdriveSkipped` sur chaque append). Il peut
                # paraitre frais et avoir perdu les `[REPAIRED]` : un verdict
                # 0/2/3 porterait sur une source morte. Act-then-degrade : le
                # rapport reste affiche, mais le code de sortie dit « je ne
                # sais pas » — et une lane qui suit le mandat n'alerte pas le
                # user sur un 2 qu'elle n'a pas les moyens de mesurer.
                print(f"WARNING: MCP_PROXY_BEARER absent — le miroir G: n'est plus "
                      "ecrit depuis #4131 ; mesure DEGRADEE (sortie 1 quoi qu'il "
                      "lise). Bearer du siege : variable "
                      f"{ORGAN_ENV_POINTER} (chemin du fichier CLE=valeur du "
                      "siege, à la portée User) ou --env-file. Rejeu "
                      "explicite : --dashboard-dir ou --dashboard-file.",
                      file=sys.stderr)
                degraded_source = True
                degraded_reason = ("instrument incomplet : store PG non lu "
                                   "(MCP_PROXY_BEARER absent), le miroir G: n'est "
                                   "plus ecrit depuis #4131 — codes 0/2/3 non "
                                   "fiables")
            if args.dashboard_dir:
                dash_dir = Path(args.dashboard_dir)
            else:
                dash_dir = (Path(os.environ.get("ROOSYNC_SHARED_PATH") or DEFAULT_SHARED)
                            / "dashboards")
            paths = default_dashboard_files(dash_dir)
            entries, errors = load_entries(paths)

    for err in errors:
        print(f"WARNING: dashboard illisible — {err}", file=sys.stderr)

    escalations = collect_escalations(entries, now, cycles=args.cycles,
                                      cycle_hours=args.cycle_hours,
                                      archive_window_hours=args.archive_window_hours)
    # #5232 (decision ai-01 27/12) : une lane au nom d'espace = chemin n'est
    # pas une lane qu'on compte parmi les lanes en retard. Ses escalades
    # restent dans le total : rangees a part, jamais retirees. Se lit sur
    # TOUTE la lecture, AVANT le filtre `--lane` — un filtre ne doit ni
    # creer ni dissimuler une lane non conforme.
    apart_lanes = nonconforming_lane_identities(entries)
    message_ids = escalation_message_ids(entries)
    # #5232 : `--lane machine:workspace` — la sortie et le code de sortie ne
    # derivent que de cette lane. Le resume par lane porte la FLOTTE : la lane
    # qui se filtre lit encore les echeances des autres. Un nom que RIEN dans
    # la lecture ne porte est une erreur d'instrument — un 0 serait un faux
    # « lane propre » sur une lane jamais lue.
    shown_entries = entries
    fleet_summary = None
    apart_summary = None
    lane_target = lane_filter_identity(args.lane) if args.lane else None
    if lane_target is not None:
        full_summary = lane_summary(entries, escalations)
        fleet_summary = {lane: row for lane, row in full_summary.items()
                         if lane not in apart_lanes}
        apart_summary = {lane: row for lane, row in full_summary.items()
                         if lane in apart_lanes}
        if lane_target not in {lane_identity(entry["lane"]) for entry in entries}:
            print(f"ERROR: lane inconnue — aucune entree lue ne porte "
                  f"`{args.lane}` (machine:workspace) ; erreur d'instrument, "
                  f"pas un 0 : verifier le nom et que le dashboard de cette "
                  f"lane a ete lu", file=sys.stderr)
            PROGRESS.summary(extra="sortie 1")
            return 1
        shown_entries = [entry for entry in entries
                         if lane_identity(entry["lane"]) == lane_target]
        escalations = [item for item in escalations
                       if lane_identity(item["lane"]) == lane_target]
    code, reason = verdict(escalations)
    # #5002 : une escalade ouverte dont la derniere copie lisible sort de la
    # fenetre cesse d'etre mesuree — sans etat, l'organe ne la retrouve pas.
    # L'avis part pendant le dernier delai de sonnerie : re-poster ou reparer.
    window_notices = window_exit_notices(escalations, now,
                                         args.cycles * args.cycle_hours)
    for notice in window_notices:
        print(f"WARNING: escalade qui sort de la fenetre de lecture — {notice}",
              file=sys.stderr)
    # #5002 : le census dit lui-meme pourquoi il n'a pas repondu — un siège au
    # build anterieur, un PG muet, un kill-switch : la fenetre de 48 h est
    # alors la SEULE lecture, et les declarations plus vieges restent aveugles.
    if (source == "store" and census_report and not census_report.get("served")
            and not census_report.get("disabled")):
        print(f"WARNING: census du journal non servi (#5002) — "
              f"{census_report.get('reason') or census_report.get('instrument_error')}"
              f" ; une escalade dont l'archive a plus de "
              f"{args.archive_window_hours:.0f} h reste invisible", file=sys.stderr)
    if source == "store":
        # #4729 : la ligne de telemetrie accompagne TOUT verdict store —
        # c'est elle qui distingue « store lent » de « store mort » quand
        # un exit 1 sous charge devra etre diagnostique apres coup.
        print(read_tel.render(), file=sys.stderr)
    report_kwargs = dict(
        read_telemetry=read_tel if source == "store" else None,
        scope_notices=orphan_scope_notices(shown_entries),
        window_notices=window_notices,
        census=census_report,
        inline_repairs=inline_scope_repairs(shown_entries),
        inline_with_marker=inline_scope_with_marker(shown_entries),
        unmeasured=unmeasured_closures(shown_entries, escalations),
        lane_summary=fleet_summary,
        apart_lanes=apart_lanes,
        apart_summary=apart_summary or None,
        message_ids=message_ids)
    report(escalations, code, reason, args.json, **report_kwargs)
    # #5232 (seat-pass) : une passe COMPLETE du siege est retenue — rendu texte
    # ET rendu machine — pour les lanes du siege qui la demanderont dans les
    # 24 h. report() n'ecrit que sur son flux : le rendre dans un tampon ne
    # touche ni le magasin ni la sortie reelle.
    memo_eligible = pass_memo_eligible(args, source, degraded_source, errors,
                                       lane_target)
    memo_text = memo_json = None
    if memo_eligible:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            report(escalations, code, reason, False, **report_kwargs)
        memo_text = buf.getvalue()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            report(escalations, code, reason, True, **report_kwargs)
        memo_json = buf.getvalue()
    memo_lane = None
    if args.author is not None:
        parsed_memo_author = parse_ring_author(args.author)
        memo_lane = f"{parsed_memo_author['machineId']}:{parsed_memo_author['workspace']}"
    ring_outcome = "not-requested" if not args.ring else (
        "not-due" if code != 2 else None)

    def store_complete_pass():
        """Retient la passe complete a cote du verrou du siege (#5232 seat-pass)."""
        if memo_text is None:
            return
        record = {
            "schema": PASS_MEMO_SCHEMA,
            "seat": _seat_id(),
            "measured_at": _utc_iso(now.timestamp()),
            "measured_epoch": now.timestamp(),
            "lane": memo_lane,
            "exit": code,
            "reason": reason,
            "ring": {"requested": bool(args.ring), "outcome": ring_outcome},
            "text": memo_text,
            "json": json.loads(memo_json),
        }
        if not write_seat_pass(seat_pass_path(), record):
            print("WARNING: resultat de passe non retenu (#5232 seat-pass) — "
                  "ecriture de la memoire du siege en echec ; la passe reste "
                  "valide, les lanes du siege referont une passe",
                  file=sys.stderr)

    if source == "mirror" and not paths:
        print("ERROR: aucun dashboard a lire — « rien a signaler » serait un mensonge "
              "sur une mesure absente", file=sys.stderr)
        PROGRESS.summary(extra="sortie 1")
        return 1

    # Plafond de fraicheur du miroir : la plus recente entree doit dater de
    # moins d'un cycle. Un miroir gele ne renvoie pas une erreur de lecture —
    # il repond un « rien a signaler » sur des donnees mortes, ce qui est pire.
    # Pas de sonnerie sur des donnees mortes : faux positif garanti.
    if (source == "mirror"
            and mirror_is_stale(entries, now, cycle_hours=args.cycle_hours)):
        print("ERROR: miroir gele — entree la plus recente plus vieille qu'un cycle ; "
              "mesure non fiable, aucune sonnerie sur des donnees mortes",
              file=sys.stderr)
        PROGRESS.summary(extra="sortie 1")
        return 1

    if errors:
        # Fail-closed : une moitie de dashboards illisible peut cacher une
        # escalade — ou le [REPAIRED] qui ferait taire celle mesuree. Ce qui a
        # ete mesure est rapporte ci-dessus, mais l'instrument ne peut pas
        # annoncer un 0 ou un 2 confiant.
        if code == 2 and args.ring:
            # W3 (review #4655) : la sonnerie est ANNULEE sur mesure partielle —
            # une fenetre aveugle peut cacher la clôture ; un faux reveil coute
            # une intervention humaine. Le cycle suivant re-sonnera sur une
            # lecture complete.
            print("ERROR: sonnerie ANNULEE — mesure partielle (dashboard(s) "
                  "illisible(s)) ; l'echeance mesuree reste due, relancer au "
                  "cycle suivant sur une lecture complete", file=sys.stderr)
        print(f"ERROR: {len(errors)} dashboard(s) illisible(s) sur {len(paths)} — "
              f"mesure partielle, codes 0/2/3 non fiables", file=sys.stderr)
        PROGRESS.summary(extra="sortie 1")
        return 1

    if code == 2 and args.ring:
        overdue = [e for e in escalations if e["status"] == "overdue"]
        repairable = [e for e in overdue
                      if not e.get("known_defect") and not e.get("reader_defect")]
        if lane_target is not None and not repairable:
            ring_outcome = "skipped-lane"
            # (#5232, review rx#5816) : un passage FILTRE ne poste jamais le
            # resume « a part » : ce resume ne nomme aucune lane et son
            # empreinte est une constante par tranche — il eteindrait le
            # resume de la FLOTTE avec le compte de la seule lane filtree.
            # Le resume appartient a la passe de flotte (sans --lane).
            print("ring: --lane sans panne reparable — le resume « a part » "
                  "appartient a la passe de flotte (sans --lane) ; rien "
                  "n'est poste depuis un filtre de lane", file=sys.stderr)
        elif not args.ring_bearer:
            ring_outcome = "no-bearer"
            print("ERROR: --ring demande sans bearer (--ring-bearer, MCP_PROXY_BEARER "
                  f"ou fichier --env-file / {ORGAN_ENV_POINTER}) — la sonnerie "
                  "N'EST PAS partie",
                  file=sys.stderr)
            # La mesure elle-meme est complete (source store, sans erreur) :
            # elle est retenue ; la sonnerie, non partie, ne l'est pas.
            store_complete_pass()
            PROGRESS.summary(extra="sortie 1")
            return 1
        else:
            # #4896 (decision (b)) : les sonneries deja vues viennent des entrees
            # DEJA LUES (le dashboard global en fait partie) — aucune lecture
            # supplementaire ; la decision reste inter-sieges (aucun hote).
            # #5041 : la sonnerie est signee de la lane qui a fait la passe.
            # #5232 seat-pass : cet auteur est pris d'un ARGUMENT EXPLICITE
            # (--author, sinon --lane) — plus jamais deduit du repertoire
            # courant ; sans argument, la sonnerie part sous l'estampille par
            # defaut de l'hote et le WARNING le dit.
            author = ring_author(args.author, args.lane)
            if author is None:
                print("WARNING: auteur de la sonnerie non resolu — aucun argument "
                      "explicite (--author machine:workspace, ou --lane "
                      "machine:workspace) ; l'organe ne deduit plus l'auteur du "
                      "repertoire courant (#5232) — le dashboard l'estampillera du "
                      "defaut de son hote (#5041)", file=sys.stderr)
            outcome = publish_ring(overdue, args.ring_url, args.ring_bearer,
                                   timeout=args.ring_write_timeout,
                                   now=now.timestamp(),
                                   seen_ring_entries=entries,
                                   window_notices=window_exit_notices(
                                       escalations, now,
                                       args.cycles * args.cycle_hours,
                                       repairable_only=True),
                                   author=author)
            if outcome == "muted":
                ring_outcome = "muted"
                # Decision (b) : toutes les lanes du lot ont deja ete sonnees
                # dans la tranche (ou le lot a retreci) — pas de nouvelle
                # sonnerie, l'echeance reste due et le lendemain re-sonne.
                # #5041 : un lot sans panne reparable sonne un resume par tranche,
                # muet quand ce resume a deja ete lu — le libelle ne dit pas
                # « lane » : un resume n'en nomme aucune.
                # Suivi #5021 : pas de `return 2` ici — sur une source degradee
                # (miroir G: alors que PG est configure), le 2 consacrerait une
                # mesure faite hors de la source de verite ; la suite le ramene a 1.
                print(f"ring: echeance(s) due(s) mais deja sonnee(s) dans "
                      f"la tranche de 24 h (#4896) — aucune nouvelle sonnerie "
                      f"({len(overdue)} escalade(s))", file=sys.stderr)
            elif not outcome:
                ring_outcome = "failed"
                # La dette ne doit pas disparaitre derriere l'echec de sonnerie :
                # le rapport (et le JSON) sont deja sortis AVANT la tentative, donc
                # la mesure est dans la sortie ; la LIGNE porte en plus le compte.
                print(f"ERROR: la sonnerie N'EST PAS partie (transport, borne "
                      f"{args.ring_write_timeout:g} s) — {len(overdue)} echeance(s) "
                      f"depassee(s) reste(nt) due(s) ; relancer au cycle suivant",
                      file=sys.stderr)
                store_complete_pass()
                PROGRESS.summary(extra="sortie 1")
                return 1
            elif outcome == "deduplicated":
                ring_outcome = "deduplicated"
                print(f"ring: sonnerie deja presente sur le dashboard global pour "
                      f"ce lot aujourd'hui ({len(overdue)} escalade(s)) — aucune "
                      f"nouvelle entree", file=sys.stderr)
            else:
                ring_outcome = "posted"
                print(f"ring: sonnerie ASK-USER postee sur le dashboard global "
                      f"({len(overdue)} escalade(s))", file=sys.stderr)

    if degraded_source:
        # Meme logique act-then-degrade : ce que le miroir a dit est rapporte
        # (et sonne) ci-dessus, mais le code de sortie ne peut pas le
        # consacrer — la mesure ne portait pas sur la source de verite.
        print(f"ERROR: {degraded_reason}", file=sys.stderr)
        PROGRESS.summary(extra="mesure DEGRADEE")
        return 1

    # #5232 seat-pass : la passe complete est retenue AVANT de rendre la main —
    # son code de sortie est celui que les lanes du siege reliront sous 24 h.
    store_complete_pass()
    PROGRESS.summary()
    return code


if __name__ == "__main__":
    sys.exit(run_cli())
