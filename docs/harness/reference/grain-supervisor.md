# Grain Supervisor — invocation en arrière-plan

**Issue :** #4833 · **Définition :** `.claude/configs/agents/grain-supervisor.md`
**Portée :** un grain déjà arbitré, une PR, un coordinateur qui décide du merge.

## Quand l'invoquer

Utiliser `grain-supervisor` quand la lane principale peut confier un grain borné sans attendre la production : critères exécutables, périmètre et arrêts écrits, aucune décision ouverte, aucune PR non fusionnée requise. Ne pas l'utiliser pour un arbitrage, un geste d'infrastructure, une preuve live inaccessible au siège, ou du code critique que la lane doit garder.

Le brief suit le [grain template et le protocole de délégation](https://github.com/jsboige/claudish/blob/main/docs/reference/delegation-protocol.md). Il doit nommer le dépôt, l'issue, la base, le prédicat, les fichiers inclus/exclus, les commandes d'acceptation et les gardes cibles. Les gardes Grain/`prev`/nav-chain/README/twin ne s'appliquent que si le dépôt cible les déclare.

## Déploiement

La source est déployée globalement, donc disponible dans les autres workspaces :

```powershell
powershell.exe -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target agents -DryRun
powershell.exe -ExecutionPolicy Bypass -File .claude/configs/scripts/Deploy-GlobalConfig.ps1 -Target agents
```

Exécuter le déploiement depuis le checkout principal après fusion, jamais depuis un worktree jetable. `-DryRun` ne copie rien. La définition installée est `~/.claude/agents/grain-supervisor.md`. Vérifier sa présence dans l'inventaire d'agents de la session consommatrice ; ne pas confondre fichier déployé et agent effectivement invoqué.

## Invocation non bloquante

```text
Agent(
  subagent_type: "grain-supervisor",
  model: "sonnet",
  run_in_background: true,
  prompt: "<grain complet + identité machine:workspace + coordinateur>"
)
```

`run_in_background:true` est le contrat qui libere le tour de la lane. Les appels `call_agent` / `run_conversation` faits **à l'intérieur** du superviseur restent synchrones pour lui ; ils ne bloquent pas le parent parce que c'est le superviseur entier qui est en arrière-plan. Ne pas ajouter de cron ou de tâche planifiée pour simuler cette asynchronie.

La lane continue un autre grain. Elle reprend le superviseur sur sa notification de terminaison (ou via `ListAgents`/`SendMessage` si un complément est nécessaire), avec un seul observateur par condition. Elle ne pollue pas le superviseur de polls et ne lance pas un doublon du même grain.

## Mapping difficulté → modèles

| Profil | Production | Vérification indépendante |
|---|---|---|
| simple | Luna (`notebook-coder-luna`) ou Swift (`notebook-coder`, capacity gate) | MiniMax / rôle Sonnet |
| standard | MiniMax (`notebook-coder-minimax`) ou rôle Sonnet | GLM / Terra |
| difficile | GLM (`agent_spec` avec `model:"glm-5.3"`) ou Terra exposé | Opus / Sol après approbation du coût ; sinon handoff sans PASS |
| tres difficile | rôle Opus / Sol après justification et approbation écrites | coordinateur ou second vérificateur distinct |

Cette table route une intention, elle ne prouve pas la disponibilité. Avant chaque famille d'appels, le superviseur exécute `list_agents` ; il contrôle ensuite `model_used`, `effective_config` ou `effective_conversation`. Un id absent, un mauvais paramètre (`agent_id` au lieu de `agent`) ou un fallback vers `analyst` est un blocage, pas une mesure du modèle demandé. Voir le [guide sk-agent](sk-agent-usage-guide.md) pour transports et limites.

La règle globale `always-sonnet-subagent` s'applique : l'appel `Agent` du parent passe un `model` explicite (par défaut le tier sous le parent : `sonnet` sous Opus/Fable, `haiku` sous Sonnet/Haiku ; `haiku` pour les sous-agents de volume). Opus/Fable natif exige necessite, cout approuve et justification ecrite. Le superviseur ne contourne jamais cette politique via un héritage de modèle.

## Comment la lane supervise le superviseur

1. **Avant production** : vérifier claims/PRs, brief, worktree dédié et modèle effectivement disponible. Le superviseur ne doit pas écrire avant ces contrôles.
2. **Pendant** : une notification par superviseur, pas de second timer. Une pause sk-agent se reprend avec le même `conversation_id` et `options.continue` ; une passe saturée utilise `pass-resumer` avec un résumé de 4 000 caractères maximum, jamais l'historique entier.
3. **Avant PR** : le producteur n'est pas son vérificateur. Le vérificateur reçoit issue/source/diff, rejoue les acceptations et note les mutations. Le superviseur relit les claims et le dashboard frais avant livraison.
4. **Après PR** : vérifier commit, branche distante, URL PR et CI au head. Le coordinateur reçoit la PR ; le superviseur ne merge pas, ne s'approuve pas et ne ferme pas l'issue.
5. **Au compte rendu** : exiger verdict, PR, modèles/fallback, tests/gardes, durées murales, tokens et coûts réellement exposés. `NOT_EXPOSED` ou `UNVERIFIED` sont des résultats valides ; une estimation présentée comme mesure ne l'est pas.

## Preuve d'acceptation #4833

Les tests Pester `scripts/testing/unit/grain-supervisor-contract.Tests.ps1` valident hors ligne le frontmatter, le déploiement, le mapping, l'invocation background et les garde-fous. Ils ne lancent ni Agent, ni workflow sk-agent, ni appel payant.

### Run de preuve observé — 2026-11-20

La lane `myia-ai-01:roo-extensions` a invoqué ce superviseur en `run_in_background:true` sur un grain réel (jsboige-mcp-servers#1530, profil `standard`) et a continué son propre travail pendant le run (vérification firsthand des tests de contrat, lecture du dashboard, baseline des acceptations) — son tour n'a pas été bloqué.

- **Verdict** : `READY_FOR_COORDINATOR` ; PR [jsboige-mcp-servers#1826](https://github.com/jsboige/jsboige-mcp-servers/pull/1826), tête `371807e6`, mergée `53112d89` le 2026-11-20 ; CI non finale au rapport, finale vérifiée verte le 2026-11-21.
- **Producteur** : session Claude Code du superviseur (rôle Sonnet), `model_used` non exposé par le harnais. **Vérificateur** : `analyst-glm5`, `model_used: glm-5.3`, conversation `459739ea-655e-4b3b-bc66-83424383d605`, aucun fallback.
- **Coût mesuré** : durée murale superviseur **5 min 51 s** (16:49:33Z→16:55:24Z), durée observée par l'appelant **6 min 22 s** ; **154 306 tokens** de session du sous-agent (mesure du harnais) ; vérificateur **4 465 input / 618 output**, `cached` NOT_EXPOSED ; 1 `list_agents` + 1 `call_agent`, zéro retry.
- **Non vérifié au rapport** : exécution des tests par le vérificateur (preset sans outils — conformité diff/spécification seulement) ; run E2E d'un preset sk-agent comme producteur (celui du run observé était la session Claude Code du superviseur).

### Résidus clos — 2026-11-21 (po-204)

- **CI finale au head, verte** : ms#1826 7/7 (`test-sk-agent` pass) ; #4846 13/13 (Node 20/22, gitleaks, Pester, pointeur submodule).
- **Chaîne de livraison complète** : ms#1826 merge `53112d89` ancêtre du gitlink `36945178` (bumps #4852 + #4855) ; #4846 merge `ae98e59b` (2026-11-20).
- **Second siège déployé** : `myia-po-2024` — déploiement canonique depuis le checkout principal (`Deploy-GlobalConfig.ps1 -Target agents`), parité SHA-256 source ↔ `~/.claude/agents/grain-supervisor.md`, 12/12 tests de contrat rejoués firsthand.

La fermeture de #4833 reste au coordinateur.
