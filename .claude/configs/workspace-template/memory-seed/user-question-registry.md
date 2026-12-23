# Questions user — {{WORKSPACE}} : pas de registre ici

Mandat user du 05/12/2026 : les questions **agent → user** sont soumises **exclusivement sur
le dashboard `global`**, mutualisées pour toutes les lanes ; plus de gestion individuelle
dans les mémoires. Ce fichier ne porte donc **aucun état**.

- **Où** : une entrée fixe `ASK-USER` par lane sur le dashboard `global` : son bloc épinglé
  (`update`, `section:"pinned"`), réécrit en entier quand l'ensemble des questions change.
  Zéro question ouverte = bloc vidé (`content:""`).
- **Format** (5 champs, phrases simples, jamais un mot plus fort que ce qui a été mesuré) :
  ce qui se passe · ce qui est demandé (oui/non, ou a/b/c) · ce qui arrive sans réponse ·
  ce que la lane recommande · échéance ; plus la date, et **comment vérifier qu'elle est morte**.
- **Réponse user** : marquée close sur le `global` (date, par quoi).

Règle complète : section « User Arbitration » du `~/.claude/CLAUDE.md` global.
