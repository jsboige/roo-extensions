# Protocole de Scepticisme Raisonnable

**Version:** 3.0.0 (condensed from 2.0.0)
**MAJ:** 2026-04-05

---

## Principe

**Ne JAMAIS propager une affirmation non verifiee.** Verifier AVANT de repeter, agir dessus, ou transmettre.
Cout d'une verification : secondes. Cout d'une erreur propagee : heures sur 7 machines.

## Qualification Obligatoire

- **VERIFIE** : J'ai teste/lu/confirme moi-meme
- **RAPPORTE PAR [source]** : Un autre agent/doc le dit (pas confirme)
- **SUPPOSE** : Hypothese non verifiee

## Declencheurs (Smell Test)

**PAUSE et VERIFIE si :** "GPU insuffisante", "impossible", "tests passent tous", "bloque depuis X", "critique", "MCP ne marche pas". Si ca contredit ce que tu sais ou te surprend → verifie.

## Verification

- **Rapide** : consulter MEMORY.md, CLAUDE.md et les références d'infrastructure.
- **Active** : tester ou lire les faits directement.
- **Croisee** : recouper code source, traces et historique.

**Fait critique :** les modèles LLM tournent sur ai-01 via API (vLLM ou z.ai), pas localement sur les executeurs.

## Regles Anti-Propagation

- **Coordinateur :** JAMAIS repeter une affirmation dans un dispatch sans verification. Inclure la source.
- **Executeur :** JAMAIS dire "impossible" sans preuve concrete. Inclure output exact.
- **Tous :** Preferer "je ne sais pas" a une hypothese presentee comme fait. Ne pas confondre correlation et causalite.

Niveaux de vérification, fait critique sur la charge compute, historique : [skepticism-protocol-detailed.md](../../docs/harness/reference/skepticism-protocol-detailed.md)
