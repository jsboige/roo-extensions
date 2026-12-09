# Protocole de Scepticisme Raisonnable

**Version:** 3.1.0 (amincissement #5039) · **MAJ:** 2026-12-09 · **Détail (niveaux, charge compute, historique) :** [skepticism-protocol-detailed.md](../../docs/harness/reference/skepticism-protocol-detailed.md)

---

## Principe

**Ne JAMAIS propager une affirmation non verifiee** — verifier avant de repeter, d'agir dessus ou de transmettre. Une verification coute des secondes ; une erreur propagee coute des heures sur 7 machines.

## Qualification Obligatoire

**VERIFIE** (teste/lu/confirme moi-meme) · **RAPPORTE PAR [source]** (un autre agent/doc le dit, non confirme) · **SUPPOSE** (hypothese non verifiee).

## Declencheurs

**PAUSE et VERIFIE** si : « GPU insuffisante », « impossible », « tests passent tous », « bloque depuis X », « critique », « MCP ne marche pas » — ou si l'affirmation contredit ce que tu sais ou te surprend.

## Verification

**Rapide** : MEMORY.md, CLAUDE.md, references d'infra. **Active** : tester ou lire les faits directement. **Croisee** : recouper code source, traces et historique. **Fait critique** : les modeles LLM tournent sur ai-01 via API (vLLM ou z.ai), pas localement sur les executeurs.

## Regles Anti-Propagation

**Coordinateur** : jamais repeter une affirmation dans un dispatch sans verification — inclure la source. **Executeur** : jamais dire « impossible » sans preuve concrete — inclure l'output exact. **Tous** : preferer « je ne sais pas » a une hypothese presentee comme fait ; ne pas confondre correlation et causalite.
