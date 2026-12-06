# Claude Code Global Configuration Templates

Ce repertoire contient les templates de configuration Claude Code deployables globalement (`~/.claude/`).

## Structure

```
configs/
├── README.md                    # Ce fichier
├── user-global-claude.md        # Template pour ~/.claude/CLAUDE.md
├── settings.template.json       # Canon flotte ~/.claude/settings.json (merge, pas copie)
├── fleet-manifest.json          # Etat MCP attendu par machine (verifie par scripts/diagnostic/verify-fleet-manifest.py, #2416)
├── agents/                      # Agents generiques (-> ~/.claude/agents/)
│   ├── code-explorer.md
│   ├── git-sync.md
│   ├── test-runner.md
│   └── workers/
│       ├── code-fixer.md
│       ├── doc-updater.md
│       └── test-investigator.md
├── skills/                      # Skills generiques (-> ~/.claude/skills/)
│   ├── validate/SKILL.md
│   ├── git-sync/SKILL.md
│   ├── debrief/SKILL.md
│   └── redistribute-memory/SKILL.md   # Redistribution 5-tier harness/memoire
├── commands/                    # Commands generiques (-> ~/.claude/commands/)
│   ├── switch-provider.md
│   └── debrief.md
└── rules/                       # Regles globales (-> ~/.claude/rules/) — SEULE copie (#2368)
    ├── degraded-escalation.md   # Escalade degradee, echeance 2 cycles (#4517)
    ├── harnais-tightening.md    # Regles 15/09 (zero question, papermill, ENABLE_TOOL_SEARCH, #3657)
    ├── shell-composite-discipline.md  # Jamais cd/rm en commande composee (#4214)
    └── uac-dryrun-discipline.md # Discipline dry-run UAC
```

## Canon settings.json (mandat user, 4e relance 29/09/2026)

`settings.template.json` declare le canon flotte de `~/.claude/settings.json` — la
reponse durable au mandat recurrent d'homogenisation (la campagne #3544
`hc-claude-settings-1.0.1`, close 7/7 le 18/09, ne couvrait que ~10 cles du bloc
env et rien n'a surveille la derive apres clôture ; bascules `model` observees
sur po-203 des la campagne).

Semantique du deploiement (`Deploy-GlobalConfig.ps1 -Target settings`) :

- **Merge canon, jamais copie** : seules les cles listees dans le template sont
  touchees. Allow-list locale, hooks locaux, `effortLevel`, `cleanupPeriodDays`
  et toute autre cle restent a la machine.
- **`<<preserve-local>>`** : la valeur locale est gardee (secrets, endpoint
  machine, lane Sol). Un `<<preserve-local>>` sur machine neuve (pas de fichier
  live) est deposé avec un WARN — les profils provider gerent l'onboarding.
- **`permissions.deny` = liste ENSURE** : les entrees canon absentes sont
  AJOUTEES ; un deny local extra (ex. `ScheduleWakeup` sur po-2025) n'est jamais
  supprime.
- **Outils coupes a la source (05/11)** : `enableArtifact: false` et
  `disableWorkflows: true` en plus du deny. Le deny refuse l'appel, mais
  claudish a mesure les schemas Artifact/Workflow encore envoyes sur 335 des
  385 requetes d'ai-01 (04-05/11). Les deux cles sont documentees comme
  interrupteurs a sens unique (aucun fichier ne les rallume). Effet a mesurer
  par claudish apres redemarrage des sessions.
- **Skills et plugins du compte claude.ai coupes (30/11)** : `syncClaudeAiSkills:
  false` et `syncClaudeAiPlugins: false`. Decision user du 30/11 21:34Z,
  « Q87 OK pour couper » (Q-87 de po-2025:claudish, rapportee par cette lane),
  sur la mesure de claudish : environ 14 000 caracteres par requete principale
  pour les 15 `anthropic-skills:*` et les plugins synchronises (05/11,
  claudish#874). La doc honore un `false` depuis `~/.claude/settings.json`, meme
  si une source geree dit `true` ; elle l'ignore depuis un `.claude/settings.json`
  de projet. Effet a mesurer par claudish sur les sessions redemarrees.
- **`CLAUDE_CODE_SUBAGENT_MODEL` = `cx@gpt-6-luna` (03/12, #5089)** : la
  variable ne gouverne que les appels **sans** `model` — le **repli** d'un
  sous-agent non nomme (agents integres, skills), pas le defaut : la regle
  globale `always-sonnet-subagent` (v2.2.0) garde `sonnet` comme defaut et
  impose un `model` explicite ou un agent `sol`/`terra`/`luna`, donc une session
  conforme ne l'atteint jamais (mesure 06/12 : les 18 definitions d'agent du
  depot et les 10 agents deployes sur po-2027 portent tous un `model:` ; les 2
  fichiers du depot sans frontmatter ne sont pas des definitions d'agent). La
  valeur accepte un id servi par claudish (mesure ai-01 du 03/12, rx#5093) : un
  appel sans `model` part sur les credits d'abonnement OpenAI (Luna, classe
  Haiku) au lieu du role sonnet, dont le repli est payant. Le motif de la
  decision user du 05/11 (plus de Swift en sous-agent) est garde. Precedence
  mesuree : `model` de l'appel > `model:` de la definition > cette variable.
- **Surete** : backup horodate avant ecriture, UTF-8 sans BOM, re-parse
  systematique apres ecriture (un settings.json casse casse toutes les sessions
  de la machine). Les deux interpreteurs (5.1 et 7) valides.
- **Tier ids = machine-local (mandat user 20/10)** : les
  `ANTHROPIC_DEFAULT_*_MODEL` sont `<<preserve-local>>` — chaque machine
  switche entre Anthropic natif et providers tiers sans que le deploy ne
  STOMPE ses ids (escalade `ai01c-proxy-profile-mixed-with-canon-20261020`
  pt 3). La coherence id `[1m]` <-> fenetre reste par machine
  (`.claude/rules/context-window.md`) ; les labels `_NAME`/`_DESCRIPTION`
  restent canon (generiques).

> **Note (#2368, maj #445 17/10/2026) :** les regles `sddd-protocol.md` et `file-writing.md` n'existent plus comme fichiers — leur contenu est replie dans les sections SDDD et Tool Discipline du `~/.claude/CLAUDE.md` global (2 lignes chacune), le detail (4 passes, qualificateurs, matrice Edit/Write) vivant dans `docs/harness/global-rules-detail.md`. Le deploiement des templates provider vers `~/.claude/settings.json` passe par `scripts/claude/` + `.claude/rules/context-window.md`. Les 4 regles de `rules/` (`degraded-escalation.md` #4517, `harnais-tightening.md` #3657, `shell-composite-discipline.md` #4214, `uac-dryrun-discipline.md`) se deploient globalement via `Deploy-GlobalConfig.ps1 -Target rules`.
>
> **Note (#2368 volet 2, 09/11/2026) :** `harnais-tightening.md` et `degraded-escalation.md` vivaient **aussi** dans `.claude/rules/` comme « copie pour les sieges ou la regle globale n'est pas deployee ». Ce doublon chargeait le meme sujet deux fois par session sur les sieges deployes (mesure : po-2027 chargeait `harnais-tightening` 2x, 14 + 32 l. ; ai-01 2x les deux). Les copies projet sont **supprimees** — la seule source est `rules/` ici, deployee dans `~/.claude/rules/`. Un siege qui n'a pas deploye le voit desormais via `scripts/diagnostic/check-global-rules.py` (relaye en `[RULES-DEPLOY]` par le pre-vol executeur), au lieu de perdre la regle en silence.

## Profils Claudish

Deux profils distincts evitent de confondre l'authentification locale Claude Code avec celle du hub :

| Profil | Usage | Authentification |
|---|---|---|
| `provider.claudish.template.json` | Hybride / pass-through Anthropic | `x-proxy-key` authentifie le hub ; une lane Anthropic native requiert l'OAuth local du client |
| `provider.claudish-proxy.template.json` | Poste neuf sans compte ni abonnement Claude/Anthropic | Deux placeholders non secrets franchissent l'onboarding local avec `forceLoginMethod: "console"`; `x-proxy-key` reste le seul credential client reel |

Les credentials des providers restent sur le hub. Ne jamais copier une cle provider dans un profil client et ne jamais reutiliser `x-proxy-key` comme `ANTHROPIC_AUTH_TOKEN`.

Deployer les profils avec `scripts/claude/Deploy-ProviderSwitcher.ps1`, puis choisir explicitement `claudish` ou `claudish-proxy` avec `Switch-Provider.ps1`.

## Deploiement

### Methode rapide (script)

```powershell
# Deployer TOUT vers ~/.claude/
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1

# Deployer un type specifique
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target agents
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target skills
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target commands
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target rules
powershell -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target claude-md
```

Cibles valides : `all` (defaut), `agents`, `skills`, `commands`, `rules`, `claude-md`.

### Methode manuelle

```powershell
# CLAUDE.md global
Copy-Item .claude/configs/user-global-claude.md $HOME/.claude/CLAUDE.md

# Agents
Copy-Item -Recurse .claude/configs/agents/* $HOME/.claude/agents/

# Skills
Copy-Item -Recurse .claude/configs/skills/* $HOME/.claude/skills/

# Commands
Copy-Item -Recurse .claude/configs/commands/* $HOME/.claude/commands/

# Rules globales
Copy-Item -Recurse .claude/configs/rules/* $HOME/.claude/rules/
```

## Hierarchie de priorite

Claude Code applique les configurations dans cet ordre (le plus specifique gagne) :

```
~/.claude/          (global - ces templates)
  └── overridden by
.claude/            (projet)
  └── overridden by
packages/X/.claude/ (sous-package)
```

Exemple : si `roo-extensions/.claude/skills/validate/SKILL.md` existe, il override
`~/.claude/skills/validate/SKILL.md` dans ce workspace uniquement.

## Workflow de mise a jour

1. **Modifier** le template dans `.claude/configs/`
2. **Commit + push** dans roo-extensions
3. Sur chaque machine : `git pull` puis relancer le script de deploiement
4. Les changements sont effectifs a la prochaine session Claude Code

## Agents generiques vs projet-specifiques

| Generique (configs/) | Projet-specifique (.claude/agents/) |
|-----------------------|--------------------------------------|
| code-fixer | roosync-hub |
| test-investigator | dispatch-manager |
| test-runner | roosync-reporter |
| code-explorer | task-worker |
| git-sync | consolidation-worker |
| doc-updater | intercom-handler |

Les agents generiques fonctionnent dans n'importe quel workspace.
Les agents projet-specifiques referent a la structure roo-extensions.
