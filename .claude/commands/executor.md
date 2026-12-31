---
description: Lance une session d'execution multi-agent RooSync (machines autres que myia-ai-01).
allowed-tools: Read, Grep, Glob, Bash, Edit, Write, mcp__roo-state-manager__*, mcp__vibesync__*, mcp__vibe-conversations__*, Task
---

# Commande : /executor

**Utilise le skill :** [`.claude/skills/executor/SKILL.md`](../skills/executor/SKILL.md). Lis-le en entier et applique-le : il est le seul porteur du contrat executor (pre-vol, collecte, selection, execution, cadence).

Cette commande ne porte plus le contrat (#5627). Elle en était une seconde copie que personne ne recevait — le skill est le chemin servi — et les deux avaient derive (42,7 Ko contre 17,7 Ko).

- **Skill, operatif** : `.claude/skills/executor/SKILL.md`
- **Detail du skill** (recits, mesures, catalogue idle I1-I8, cadence) : `docs/harness/reference/executor-skill-detailed.md`
- **Ancienne commande, mot pour mot** : `docs/harness/reference/executor-command-legacy.md` — pour memoire, pas un second porteur

## Usage

```bash
/executor
```
