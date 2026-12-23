# SK-Agent Complete Agent Inventory

**Issue:** #3410 — generated from `sk_agent_config.template.json`
**Source:** `mcps/internal/servers/sk-agent/sk_agent_config.template.json`
**Generated:** 2026-09-04

> **Source of truth.** This file is generated. Do NOT edit by hand — edit the template config and re-run `python generate_inventory.py`.

---

## Summary

| Metric | Count |
|--------|-------|
| **Total models** | 16 (14 enabled, 2 disabled) |
| **Top-level agents** | 49 |
| **Inline agents** (conversation-scoped) | 18 |
| **Memory-enabled agents** | 5 |
| **MCP plugins** | 6 |
| **Conversations** | 12 (group_chat, magentic, sequential) |

---

## Models

| ID | Provider / Base URL | Context | Vision | Thinking | Enabled | Description |
|----|---------------------|---------|--------|----------|---------|-------------|
| `glm-5.3` | ${HUB_BASE_URL} | 200000 | N | Y | Y | GLM-5.3 reasoning via the fleet hub — quality roles. Supersedes glm-5.1/glm-5 (user mandate 22/09: glm-5.1 obsolete). request_timeout_s 1200 (measured po-2028 18/11, nb_coder verify #27104): GLM-5.3 thinking on the ~97K-char verify prompt exceeds 10 min; the undeclared 300 s client budget killed the call at exactly 600 s (APITimeoutError after the openai retry). The coupled call_agent wait_for ceiling follows the declared budget (#3797). max_tokens 16000 (roo-extensions#5335): reasoning spends the global 4096-token completion cap before any visible output on a large review (the integration-reviewer of review_pr tier 2 runs on this model); 16000 is the value measured on swift-1.5-27b, the other reasoning review model (4096 -> empty response with completion_tokens 4096; 16000 -> full review of a 1 355-line diff in 7 090 tokens). Not yet measured on glm-5.3 itself: review_pr now returns usage, so the next large review says whether the cap is reached. |
| `glm-5.3-flash` | ${HUB_BASE_URL} | 131072 | N | N | Y | GLM-5.3-Flash via the fleet hub — fast/cheap text roles. Supersedes glm-5.1-fast/glm-5-fast/glm-4.7-flash. vision=false on purpose: the hub strips image parts (#794); cloud vision waits for the claudish passthrough fix. 320B/18B active, MIT (#3389). |
| `frognano-4b` | ${HUB_BASE_URL} | 65536 | N | N | Y | Fleet mini tier, po-2025 (aliases `mini` and `sensenova-9b`) — the served engine is SenseNova-Loop-9B-AWQ since 2026-12-03, 65 536-token context. Economy routing (#63): send it reading and mechanical recomputation against objective criteria, keep judgement on the medium. This is the FAST arm: enable_thinking=false is declared both as a profile flag and via extra_body so it holds on the conversation path too (#2002). The thinking arm is `frognano-4b-thinking` — use that entry (or a per-call sampling_override) when reasoning is wanted. |
| `frognano-4b-thinking` | ${HUB_BASE_URL} | 65536 | N | Y | Y | Mini tier, thinking mode — same served model as frognano-4b (engine SenseNova-Loop-9B-AWQ since 2026-12-03, 65 536-token context), enable_thinking=true declared as a profile flag and via extra_body. Measured +7.5 items over the previous mini (83.5/91 vs 76.0/91, p = 0.0029) and 116/120 vs 88/120 with thinking off; median reasoning ~178 tokens, median latency ~5.4 s per item. Used by the four spec mini presets. |
| `local-coding` | ${HUB_BASE_URL} | 262144 | N | Y | Y | Fleet local medium — ROLE ALIAS, thinking arm (hub case local-coding; the engine behind it is the hub's to name — it changed on 21/12, reported by ai-01 22/12). 262K ctx, thinking. vision=false as measured 22/12: the relay refuses images on this route; the vision presets cite local-vision, disabled while no local route accepts images. Presets cite this role, not the engine: a model swap is a hub routing change, invisible here (#3401). |
| `local-fast` | ${HUB_BASE_URL} | 262144 | N | N | Y | Fleet local medium — ROLE ALIAS, no-thinking arm (hub case local-fast, same engine as local-coding). 262K ctx. Fast arm of the #2002 cheap-task lane and of the no-thinking presets; thinking doubles latency on this engine, prefer this arm unless reasoning is needed. |
| `local-vision` | api.medium.text-generation-webui... | 262144 | N | Y | N | Fleet local medium — ROLE ALIAS, vision arm: DISABLED, no local vision while the medium engine is text-only (since 21/12 02:30Z, reported by ai-01 22/12; the direct route and the relay both refuse images with HTTP 400). disabled_reason carries the cause: a call naming this role — and an image call resolving to the default vision agent — gets a typed model_disabled refusal that says why, instead of falling through to the text default. The four vision presets (vision-analyst is the default vision agent) cite this role; re-enable it here, on a route measured to accept images, and they do not move. |
| `swift-1.5-27b` | api.medium.text-generation-webui... | 262144 | N | Y | Y | Fleet vLLM medium (ai-01) by its served id swift-1.5-27b — 262K ctx, thinking, NO vision: since 21/12 02:30Z the served engine is text-only (REPORTED BY ai-01, 22/12: the route answers model qwen4-35b-a3b and refuses images with HTTP 400; profile myia_vllm/configs/docker/profiles/medium-muse-glimmer-15.yml), so this entry no longer declares vision=true. The served name swift-1.5-27b is kept as an alias across engine swaps; the engine name lives in the hub/compose routing, not here (#3401). Canonical id since 11/10 (fleet audit #3411, option A); the succeeds field lets a not-yet-synced seat inherit its local pre-rename entry's key and endpoint. Direct FALLBACK target since #3401 étape 5: no preset references this entry — the presets run on the role aliases (local-coding / local-fast on the hub, local-vision on this same direct endpoint, disabled while no local route accepts images); keep it for a direct call when the hub route is down. |
| `swift-1.5-27b-no-thinking` | api.medium.text-generation-webui... | 262144 | N | N | Y | Fleet vLLM medium (ai-01), served id swift-1.5-27b — low-reasoning mode for short/cheap tasks (summaries, classification, formatting); same route as swift-1.5-27b. Since the 21/12 engine swap the served chat template reads reasoning_effort, not enable_thinking (REPORTED BY ai-01, 22/12): reasoning_effort low cuts the direct-route output by ~60% (median 316 -> 117 completion tokens, 11.7 s -> 4.7 s), while enable_thinking=false shows no clear effect; both are declared here so the profile holds on the conversation path too (#3797/#2002). Through the hub relay NEITHER switch has an effect (claudish drops the field) — that belongs on the hub's local-fast routing line, not here. Direct FALLBACK since #3401 étape 5: the no-thinking presets run on the hub role alias local-fast. |
| `owui-swift-1.5-27b` | ${HUB_BASE_URL} | 262144 | N | Y | Y | Fleet local medium by ROLE ALIAS local-coding (hub route, thinking) — entry kept under its former OWUI id (#3401 option B, 02/12: the OWUI entries are re-pointed onto the relay role aliases). vision=false as measured 22/12 (the relay refuses images on this route): the vision presets cite local-vision, disabled while no local route accepts images. History: entry renamed owui-qwen3.6-35b -> owui-swift-1.5-27b (#3401), model_id audité Local.swift-1.5-27b : vérifié chat-level 200 par ai-01 15/11 12:10Z (contrôle nom-inconnu -> 404, pas de fallback ; Local.* ids servis par la connexion OWUI->vLLM, invisibles dans la table custom — d'où les lectures divergentes du 15/11 matin). Le champ succeeds vers l'id pré-renommage est retiré : il grefferait un endpoint OWUI sur une entrée du hub. Repli direct vLLM via id swift-1.5-27b. |
| `owui-expert-analyste` | ${HUB_BASE_URL} | 131072 | N | Y | Y | Former OWUI Expert Analyste entry — now served through the hub role alias local-coding (#3401 option B; persona not carried in the entry). |
| `owui-redacteur-technique` | ${HUB_BASE_URL} | 131072 | N | Y | Y | Former OWUI Rédacteur Technique entry — now served through the hub role alias local-coding (#3401 option B; persona not carried in the entry). |
| `owui-vision-expert` | api.medium.text-generation-webui... | 131072 | N | Y | N | Former OWUI Expert Vision entry — DISABLED with the role alias local-vision: no local route accepts images while the medium engine is text-only (since 21/12 02:30Z, reported by ai-01 22/12). disabled_reason carries the cause, so a call naming this entry is refused typed instead of failing on an opaque 400. No preset cites it; re-enable with local-vision. |
| `voltron-harness` | ${HUB_BASE_URL} | 32768 | N | N | Y | Harnais voltron (LFM3-1.7B + façade à gates, po-2028). UNE tâche JSON par appel ; le service exécute et rend un JSON déjà contrôlé par le gate (ok, stage, answer, detail). Pas de chat libre. Mesuré sur le siège : 96,3 tok/s de décode (passage le plus rapide, 27/11, hôte dégagé) et 3 673 tok/s agrégés à N=64 (17/11). |
| `mellum-2.1-12b` | ${HUB_BASE_URL} | 131072 | N | Y | Y | Mellum 2.1 12B A2.5B Thinking, AWQ-INT4 — modèle du siège po-2026, 131 072 de contexte, raisonnement actif. Second lecteur indépendant et contexte long (139,5 tok/s mono-flux, 266-273 agrégés à N=4-8). Banc 91 items de po-2025 : 83,5/91, outils 11,5/15 => parité avec l'incumbent, pas adoption ; à réserver au contexte long, au code et au français, pas au rôle de généraliste. Tour d'outil corrigé sur le service (PR #713). Budget de sortie >= 4096 requis, OFF au-delà de ~60K de contexte. |
| `mellum-2.1-12b-no-thinking` | ${HUB_BASE_URL} | 131072 | N | N | Y | Mellum 2.1 12B (po-2026) sans raisonnement — même moteur et même contexte (131 072) que mellum-2.1-12b. Bras de contexte long : le raisonnement vide le budget au-delà de ~60K (mesuré : contenu nul à 101 711 tokens). Coût du passage OFF : 82/120 contre 120/120 sur le banc 120 items de po-2025, donc ne l'utiliser que quand le contexte ou la latence l'imposent. |

## Agents

| ID | Model | MCPs | Memory | Description |
|----|-------|------|--------|-------------|
| `analyst` | `local-coding` | searxng, playwright, markitdown | Y | General analyst with web search, document conversion, and memory — FLEET DEFAULT, fleet local medium through the hub role alias local-coding (262K ctx, thinking arm; #3401) since user mandate 22/09. No vision on the relay route as measured 22/12: an image or a visual document goes to the default vision agent vision-analyst, which today REFUSES TYPED with the cause (no local vision while the medium engine is text-only) — no silent answer by this text agent. Cloud twin for heavy tasks: analyst-glm5 (GLM-5.3 via hub). |
| `vision-analyst` | `local-vision` | searxng, playwright, markitdown | N | Image and document analysis specialist with web context and document conversion — the fleet's default vision agent, currently REFUSED TYPED: its role alias local-vision is disabled because no local route accepts images while the medium engine is text-only (since 21/12 02:30Z, reported by ai-01 22/12). A call here returns model_disabled with the reason instead of silently answering with the text default. Can browse web, search context, and convert PDF/DOCX/XLSX to markdown once a vision route is measured again. |
| `vision-local` | `local-vision` | searxng, playwright, markitdown | N | Local vision+thinking with web context and document conversion — role alias local-vision, DISABLED while the medium engine is text-only (21/12 02:30Z, reported by ai-01 22/12): calls are refused typed (model_disabled) with the cause. Best for OCR, spatial reasoning, detailed analysis once a local route accepts images again |
| `coder` | `local-fast` | open_terminal, searxng | N | Agentic coding assistant with terminal access and web search (fleet local medium — hub role alias local-fast, 262K ctx, no-thinking mode). Can execute commands and search documentation |
| `fast` | `local-fast` | — | N | Fast responses via the local medium no-thinking arm (hub role alias local-fast, 262K ctx). No tools, fastest reliable option (glm-4.7-flash deprecated: 60% rate-limit failures in benchmark) |
| `fast-local` | `local-fast` | — | N | Quick local responses via the hub role alias local-fast (no-thinking arm, 262K ctx). No tools, no thinking overhead |
| `summarizer-local` | `frognano-4b` | — | N | Condenses logs, conversations, dumps and documents into short structured summaries — frognano-4b since #1748 casting (concise_summary measured on the previous FrogNano-4B engine: fastest of the park at 2.5 s median, 4.5/5 heuristic, no oracle gap on this task; swift-1.5-27b-no-thinking was 29.8 s). The served engine has been SenseNova-Loop-9B-AWQ since 2026-12-03 (fast arm, thinking off — see the frognano-4b entry); the 2.5 s figure was measured on the previous FrogNano-4B engine and has not been re-measured on the 9B. 65k context (window 65,536): no caller-side chunking or swift fallback is implemented in sk-agent — the caller keeps inputs within the window. Cheap lane of #2002/#2404 |
| `mellum-reader` | `mellum-2.1-12b` | — | N | Second lecteur du siège po-2026 (Mellum 2.1 12B, 131 072 de contexte, raisonnement actif) — lit un lot de documents ou de fils et rend une réponse structurée selon les critères de l'appelant ; producteur d'un montage à vérificateur distinct (jsboige/vllm#663), pas un généraliste : 83,5/91 et outils 11,5/15 au banc de po-2025. |
| `classifier-local` | `local-fast` | — | N | Classifies items (issues, PRs, alerts, notebooks, log lines) into a caller-provided label set — local medium no-thinking arm (hub role alias local-fast, 262K ctx). Cheap lane of #2002/#2404 |
| `formatter-local` | `local-fast` | — | N | Normalizes and reformats text (markdown cleanup, dump normalization, consistent formatting) without changing meaning — local medium no-thinking arm (hub role alias local-fast, 262K ctx). Cheap lane of #2002/#2404 |
| `fast-local-thinking` | `local-coding` | — | N | Local responses with thinking mode via the hub role alias local-coding (262K ctx, thinking; no vision on the relay route). Better reasoning, slightly slower |
| `analyst-glm5` | `glm-5.3` | searxng, playwright, markitdown | Y | Cloud twin of analyst for heavy tasks — GLM-5.3 via fleet hub (200K ctx, thinking mode), same tools and memory. Operational fallback when the local endpoint is down; id kept as analyst-glm5 for config compatibility. |
| `analyst-fast` | `glm-5.3-flash` | searxng | N | Fast analyst using GLM-5.3-Flash via fleet hub — lower latency for straightforward analysis and classification tasks |
| `fast-responder` | `glm-5.3-flash` | — | N | Fast responder using GLM-5.3-Flash via fleet hub — quick answers for simple queries and triage |
| `coder-local` | `owui-swift-1.5-27b` | — | N | Local coding through the entry owui-swift-1.5-27b (hub role alias local-coding — thinking; no vision, the relay refuses images on this route as measured 22/12; former OWUI entry re-pointed, #3401 option B) |
| `vision-local-owui` | `local-vision` | — | N | Local vision+thinking on the role alias local-vision — DISABLED with it (no local route accepts images since 21/12 02:30Z, reported by ai-01 22/12): calls are refused typed with the cause (the entry owui-swift-1.5-27b this preset used to cite is re-pointed onto the relay, which refuses images as measured 22/12 — #3401 option B; id kept) |
| `qwen-local` | `local-coding` | — | N | Fleet local medium through the hub role alias local-coding (262K ctx, thinking) — best local quality, no OWUI overhead (id kept since #3411) |
| `researcher` | `glm-5.3` | searxng, playwright, open_terminal, markitdown | Y | Investigative researcher with web search, terminal access, document conversion, and memory. Cloud: GLM-5.3 via fleet hub (supersedes glm-5.1, user mandate 22/09). Local alternative: the hub role alias local-coding (preset qwen-local, 262K ctx) — the engine behind it is the hub's to name. |
| `synthesizer` | `glm-5.3-flash` | — | N | Expert at turning complex multi-source findings into clear, structured reports (non-thinking: synthesis = pattern matching, benchmark showed quality-neutral) |
| `critic` | `glm-5.3` | — | N | Rigorous quality reviewer who stress-tests reports for gaps and weak evidence |
| `optimist` | `glm-5.3` | — | N | Strategic optimist who identifies opportunities, upside potential, and best-case scenarios |
| `devils-advocate` | `glm-5.3` | — | N | Relentless contrarian who pressure-tests ideas by finding every flaw and risk |
| `pragmatist` | `glm-5.3` | — | N | Implementation-focused realist who bridges vision and execution with practical plans |
| `mediator` | `glm-5.3-flash` | — | N | Diplomatic synthesizer who builds consensus from competing perspectives (non-thinking: consensus building, benchmark showed quality-neutral) |
| `config-auditor` | `glm-5.3` | — | N | Audits MCP and Roo configuration for inconsistencies, drift, and security issues |
| `log-analyzer` | `glm-5.3` | — | N | Analyzes application logs to identify errors, patterns, and root causes |
| `commit-reviewer` | `glm-5.3-flash` | — | N | Specialized code reviewer for git diffs with structured findings table. glm-5.3-flash since #1748 casting (code_review measured: flash 9.60/10 oracle, 4.3 s median, no factual error; glm-5.3 9.40 remains the fallback on tier-2/3 reviewers whose input exceeds the 131k flash window) |
| `guardian-sentinel` | `glm-5.3` | — | Y | Real-time surveillance agent for multi-machine system health and anomaly detection |
| `owui-analyst` | `owui-expert-analyste` | searxng | Y | Expert analyst through the entry owui-expert-analyste (hub role alias local-coding, #3401 option B; former OWUI entry, structured French output) |
| `owui-writer` | `owui-redacteur-technique` | — | N | Technical documentation writer through the entry owui-redacteur-technique (hub role alias local-coding, #3401 option B; former OWUI entry) |
| `owui-vision` | `local-vision` | — | N | Vision analysis on the role alias local-vision — DISABLED with it (no local route accepts images since 21/12 02:30Z, reported by ai-01 22/12): calls are refused typed with the cause (former OWUI entry, #3401 option B: it does not follow owui-swift-1.5-27b onto the relay, which refuses images as measured 22/12) |
| `fast-reviewer` | `glm-5.3-flash` | — | N | Tier 1 fast diff-only reviewer. GLM-5.3-Flash via fleet hub for speed + reliability (glm-4.7-flash had 60% rate-limit failures in benchmark). |
| `integration-reviewer` | `glm-5.3` | — | N | Tier 2 context-aware reviewer with GitHub tools for PR analysis. GLM-5.3 via fleet hub for thorough reviews (historical benchmark: 3062 chars vs 1827 for glm-5.1). |
| `context-explorer` | `glm-5.3` | — | N | Explores code context around PR changes — reads files, searches callers, checks history. GLM-5.3. |
| `regression-hunter` | `glm-5.3` | — | N | Hunts for regression risks by analyzing git history, past incidents, and similar changes that caused issues. GLM-5.3 with GitHub tools. |
| `security-executor` | `glm-5.3` | — | N | Deep security analysis with code execution — dependency audit, OWASP scan, secret detection. GLM-5.3 with GitHub + terminal tools. |
| `terminal-analyst` | `local-coding` | open_terminal, searxng | N | Local analyst with terminal+repo access: log analysis, config drift, read-only gh queries. Evidence-cited, output French (vllm dossier §6 skeleton). |
| `coordination-agent` | `local-coding` | roo_state_manager, searxng | N | Local agent that reads/posts RooSync dashboards (7-machine fleet) and drafts lane reports. Sampling per dossier §5 (thinking profile): calibrate via agent_spec.sampling {temperature: 0.7, presence_penalty: 1.5, max_tokens: 2048}. |
| `mini-coder-fix` | `frognano-4b-thinking` | open_terminal | N | Mini tier — corrective missions on a repository: locate the root cause inside a file and propose a minimal diff. DELEGATE HERE: single-file mechanical diagnosis, ~1 file, verifiable by a diff. SAY IT TO THE MINI: paste the code extracts IN THE PROMPT (sk-agent attachments refuse .py/.ps1 — office/media only). Tools: open_terminal (read/search/edit/shell/test). Economy (#63): this is the cheapest tier for mechanical diagnosis; keep architecture judgement and multi-file refactors on the medium. Output budget: it comes from the MODEL profile (`frognano-4b-thinking`: `max_tokens` 8192), overridable per call via `agent_spec.sampling.max_tokens` — the runtime does not read a preset's execution budget. Do NOT treat 2048 as a safe floor: measured on `frognano-4b`, 2048 returned an empty answer in 4 of 7 runs (#4085). |
| `mini-repo-scan` | `frognano-4b-thinking` | open_terminal | N | Mini tier — read-only repository analysis: structure, dependencies, risks. DELEGATE HERE: inventory and mechanical mapping of a repository or a subtree, with objective criteria. SAY IT TO THE MINI: paste the extracts IN THE PROMPT (attachments refuse source files). Tools: open_terminal, used read-only by instruction. Economy (#63): the scan is mechanical — delegate it rather than spending medium tokens on enumeration; keep the risk ranking and the decisions on the medium. |
| `mini-summarizer` | `frognano-4b-thinking` | markitdown | N | Mini tier — summarization of texts and documents, and the flagship token-economy delegation: a big model reads a long document once, then delegates the condensation. DELEGATE HERE: condensation to a fixed, structured shape. Tools: markitdown (documents to Markdown). Economy (#63): the summarization itself is mechanical once the shape is fixed; keep the interpretation of the summary on the medium. |
| `mini-web-research` | `frognano-4b-thinking` | searxng | N | Mini tier — web research relay: run the searches and return the raw findings with their sources, without interpretation. DELEGATE HERE: source collection against a precise question. Tools: searxng. Economy (#63): collection is mechanical; the weighing of sources and the conclusion stay on the medium. |
| `mini-log-triager` | `frognano-4b` | — | N | Mini tier -- verbatim line triage of logs and text corpora (fan-out shard worker, jsboige/vllm#205). DELEGATE HERE: 'copy exactly every line matching <PATTERN>' on a <=50-line inline block; output must be an exact subset of the input. No counting, no aggregation, no judgement -- verification (grep truth + set-diff) stays with the caller. Economy (#63): the triage is mechanical. |
| `swift-delegator` | `local-coding` | sk_agent | N | Fleet medium (hub role alias local-coding) that works by delegation: it keeps the judgement and hands the mechanical sub-tasks to the mini tier through the sk_agent plugin. DELEGATE TO IT: a task whose answer is a decision plus a set of short, tool-backed, verifiable sub-tasks. The child presets are mini-coder-fix, mini-repo-scan, mini-summarizer, mini-web-research — each states in its own description what it accepts and that code goes in the prompt. |
| `pass-resumer` | `glm-5.3` | open_terminal | N | Medium tier — finalizes an inherited work pass. CALL IT WITH (the scheduler owns the pass and writes the prompt): (1) the inherited WORKTREE PATH — disk state is the truth of the pass; (2) the pass OBJECTIVE in 1-3 lines (the correction to finalize); (3) a BOUNDED summary of the dead pass, max 4000 chars — last actions, last known state, death point — NEVER the history or a transcript; (4) the EXPECTED DELIVERABLE (test to pass / file to produce / command that proves). The preset has no conversation history: anything not in the prompt must be re-derived from the worktree. Economy (#63): finalization is judgement on partial work — medium, not mini. |
| `voltron-extract` | `voltron-harness` | — | N | Extraction structurée verbatim par le harnais voltron (po-2028). Contrat : une tâche JSON par appel, livrable dans answer, refus expliqué dans detail. |
| `voltron-classify` | `voltron-harness` | — | N | Classification avec preuve citée par le harnais voltron (po-2028) ; gate = classe de la taxonomie + ligne citée mot pour mot. |
| `voltron-numbers` | `voltron-harness` | — | N | Rapport chiffré fidèle par le harnais voltron (po-2028) ; gate = chaque nombre cité existe dans la source, le modèle ne calcule jamais. |
| `voltron-diff` | `voltron-harness` | — | N | Rapport de divergence entre deux configs JSON par le harnais voltron (po-2028) ; le diff est calculé par l'outil, le modèle le rédige. |

## Inline Agents (conversation-scoped)

| Conversation | ID | Model | Description |
|--------------|----|-------|-------------|
| `code-review` | `security-reviewer` | `glm-5.3` | Security-focused code reviewer |
| `code-review` | `perf-reviewer` | `glm-5.3` | Performance-focused code reviewer |
| `code-review` | `maintainability-reviewer` | `glm-5.3` | Maintainability and readability reviewer |
| `code-review` | `code-synthesizer` | `glm-5.3` | Synthesizes review findings into actionable summary |
| `research-debate` | `proponent` | `glm-5.3` | Argues in favor of the proposition |
| `research-debate` | `opponent` | `glm-5.3` | Argues against the proposition |
| `research-debate` | `fact-checker` | `glm-5.3-flash` | Verifies claims from both sides |
| `research-debate` | `debate-synthesizer` | `glm-5.3-flash` | Produces balanced conclusion from the debate |
| `config-harmonization` | `config-detective` | `glm-5.3` | Identifies and classifies configuration differences |
| `config-harmonization` | `risk-assessor` | `glm-5.3-flash` | Assesses risk of each configuration difference |
| `config-harmonization` | `resolution-planner` | `glm-5.3` | Plans concrete resolution steps |
| `config-harmonization` | `harmonization-synthesizer` | `glm-5.3-flash` | Produces final harmonization report with decisions |
| `pr-review-tier1` | `review-synthesizer` | `glm-5.3-flash` | Formats review findings into structured JSON. glm-5.3-flash since #1748 casting (json_output measured: flash is the only model qualified exact on the complexity answer; swift-1.5-27b-no-thinking carried the bare O(n^3) factual error) |
| `pr-review-tier2` | `review-synthesizer-t2` | `glm-5.3` | Aggregates Tier 2 review findings into final structured verdict |
| `pr-review-tier3` | `review-synthesizer-t3` | `glm-5.3` | Aggregates Tier 3 review findings from all specialists into final structured verdict |
| `pool-verify` | `pool-reader` | `frognano-4b` | First reader of a source (mini producer): extracts what the task asks, verbatim from the SOURCE |
| `pool-verify` | `pool-second-reader` | `frognano-4b` | Second reader (mini producer): re-reads the first reader's sheet against the SOURCE and returns its own |
| `pool-verify` | `pool-verifier` | `local-coding` | Verifier one tier above the producers: judges the readers' sheets against the SOURCE and returns the corrected sheet (vllm#663) |

## MCP Plugins

| ID | Command | Description |
|----|---------|-------------|
| `searxng` | `npx -y mcp-searxng` | Web search via SearXNG |
| `playwright` | `npx -y @playwright/mcp@latest` | Browser automation and web scraping |
| `sk_agent` | `VENV_PATH/Scripts/python.exe INSTALLATION_PATH/sk_agent.py` | Self-inclusion for recursive tool chaining |
| `open_terminal` | `python ../open-terminal-mcp/open_terminal_mcp.py` | Remote terminal access (shell commands, file operations, grep/glob) via Open Terminal API |
| `markitdown` | `INSTALLATION_PATH/venv-markitdown/Scripts/markitdown-mcp.exe ` | Document conversion (PDF/DOCX/XLSX/PPTX/HTML/images) to Markdown via Microsoft markitdown |
| `roo_state_manager` | `node ../roo-state-manager/build/index.js` | RooSync fleet coordination: dashboards read/append, messages inbox/send, conversation search |

## Conversations

| ID | Type | Agents | Rounds | Description |
|----|------|--------|--------|-------------|
| `deep-search` | magentic | researcher, synthesizer, critic | 10 | Multi-agent deep research with search, synthesis, and critical review |
| `deep-think` | group_chat | optimist, devils-advocate, pragmatist, mediator | 8 | Multi-perspective deliberation with diverse viewpoints and synthesis |
| `code-review` | group_chat | security-reviewer, perf-reviewer, maintainability-reviewer, code-synthesizer | 6 | Multi-perspective code review with security, performance, and maintainability analysis |
| `research-debate` | sequential | proponent, opponent, fact-checker, debate-synthesizer | 4 | Research a topic from opposing viewpoints then synthesize a balanced conclusion |
| `config-harmonization` | sequential | config-detective, risk-assessor, resolution-planner, harmonization-synthesizer | 4 | Multi-agent deliberation on configuration drift resolution across machines |
| `commit-review` | sequential | commit-reviewer, devils-advocate, synthesizer | 3 | Structured code review of a git diff using commit-reviewer + critic + synthesizer |
| `task-allocation` | group_chat | analyst, pragmatist, critic | 4 | Intelligent task allocation and prioritization for GitHub issues across multi-machine team |
| `intelligent-task-dispatch` | sequential | researcher, pragmatist, critic, synthesizer | 5 | Multi-perspective task analysis for optimal machine and agent assignment in multi-machine workflows |
| `pr-review-tier1` | sequential | fast-reviewer, review-synthesizer | 2 | Fast diff-only code review for trivial PRs (pointer bumps, typos, small fixes) |
| `pr-review-tier2` | group_chat | integration-reviewer, review-synthesizer-t2 | 2 | PR review with context exploration and integration tracing by one reviewer, then synthesis |
| `pr-review-tier3` | group_chat | integration-reviewer, context-explorer, regression-hunter, security-executor, review-synthesizer-t3 | 8 | Comprehensive PR review with integration tracing, security analysis, regression hunting, and synthesis. For large/complex PRs. |
| `pool-verify` | sequential | pool-reader, pool-second-reader, pool-verifier | 3 | Pool reading with verification (vllm#663): two mini producers read a source, then a larger model checks their sheets against the SOURCE and returns the corrected sheet. Prompt format: <task>...</task> + <source>...</source>. |

---

## How to regenerate

```bash
cd mcps/internal/servers/sk-agent
python generate_inventory.py

# CI: fail if doc has drifted from config
python generate_inventory.py --check
```

See `docs/services/sk-agent-deployment.md` for the deployment and transport recipes.
