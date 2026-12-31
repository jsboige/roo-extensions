# MCP Proxy Architecture - mcp-tools.myia.io

**Version:** 1.1.0
**Decision:** 2026-04-13
**Statut:** En service (relu le 31/12/2026)

---

## Vue d'ensemble

Le sous-domaine `mcp-tools.myia.io` expose **3 MCPs** avec un bearer token commun via une **architecture 2-etages**.

```
Windows (ai-01, native)
  Proxy #1 : sparfenyuk Python + bearer auth [PR sparfenyuk/mcp-proxy#187, mergee]
    roo-state-manager stdio -> 127.0.0.1:9091/servers/roo-state-manager/mcp + bearer
    (port LAN-accessible pour le container)

Container Linux (nanoclaw)
  Proxy #2 : TBXark Go + stdio race fix [PR mark3labs/mcp-go#796, mergee]
    - searxng              (stdio local container)
    - sk-agent             (HTTP upstream -> host.docker.internal:8100/mcp)
    - roo-state-manager    (HTTP upstream -> Windows ai-01:9091 + bearer)
  -> mcp-tools.myia.io/{name}/mcp + bearer commun (sans /servers/)
```

## Pourquoi 2 etages

- **roo-state-manager doit tourner sur Windows natif** (acces filesystem `C:\Users\...\globalStorage\`, npm Windows-only) — non containerisable raisonnablement
- **Le container expose le sous-domaine** (nanoclaw, reverse proxy existant)
- **Le container doit joindre Windows via HTTP** — sparfenyuk et TBXark ne supportent que stdio pour les backends locaux

## Pourquoi 2 proxies differents

- **Sparfenyuk (Python) cote Windows** : evite la race Go sur stdio (langage different)
- **TBXark (Go) cote container** : seul des deux a supporter upstream HTTP (necessaire pour joindre Windows)
- Les 2 PR upstream (#187 Python, #796 Go) sont **complementaires, pas redondantes**
- **Fallback** : si sparfenyuk Windows pose probleme, rebuild TBXark Go-patched en drop-in (TBXark a deja bearer auth natif)

## Bug concurrence Go (PR #796)

- Affecte `client/transport/stdio.go` dans mcp-go : Write concurrent sur stdin = entrelacements
- TBXark container l'utilise pour searxng (stdio backend) -> correctif requis
- TBXark container ne l'utilise pas pour sk-agent ni roo-state-manager (HTTP upstream) -> non concernes
- PR #796 mergee le 14/04/2026 : l'image upstream epinglee porte le correctif, plus de construction depuis le fork

## Bearer token partage

- **Valeur courante** : heritee du TBXark `D:\Tools\mcp-proxy-rsm` precedent (inchangee pour cette migration)
- **Rotation = synchro obligatoire** : Windows env `MCP_PROXY_AUTH_TOKEN` + container env TBXark + clients (Roo, Claude Code, nanoclaw Bot)
- **Partage via RooSync** (GDrive), **jamais git**

## Chemins : `/servers/` sur l'hote seulement

Mesure du 31/12/2026 sur ai-01 (POST `initialize`, codes HTTP seuls) :

| Etage | Chemin servi | L'autre forme |
|-------|--------------|---------------|
| Hote, sparfenyuk `:9091` | `http://127.0.0.1:9091/servers/roo-state-manager/mcp` (200) | `/roo-state-manager/mcp` : **404** |
| Container, TBXark `:9090`, donc `https://mcp-tools.myia.io` | `/roo-state-manager/mcp` (401 sans jeton) | `/servers/roo-state-manager/mcp` : **404** |

Le saut du container vers l'hote porte donc `/servers/`, et les clients ne le portent pas. `docker/mcp-proxy/config.template.json` avait garde l'ancienne forme de l'hote alors que la config en service avait la bonne : un deploiement depuis le modele aurait coupe roo-state-manager pour tous les clients distants. Garde : test 4b de `scripts/testing/harness/test-mcp-proxy-template-timeout.ps1`.

## Scheduled Task Windows

- **Nom** : `MCP-Proxy-RSM` (repris de TBXark)
- **En service** : sparfenyuk via `D:\Tools\mcp-proxy-sparfenyuk\` (`run-proxy.cmd` + `named-servers.json` + `install-schtask.ps1`)
- **Ancien** : TBXark `D:\Tools\mcp-proxy-rsm\`, n'est plus lance
- **Trigger** : at-logon, restart 5x, ExecutionTimeLimit zero
- **Installation** : `powershell -ExecutionPolicy Bypass -File D:\Tools\mcp-proxy-sparfenyuk\install-schtask.ps1` (admin requis)

### Priorite disque de la tache (22/12/2026, #5634)

Le Planificateur donne la priorite **7** a une tache qui n'en demande pas d'autre : le proxy et tous ses enfants lisent alors le disque en **basse priorite**, et `start /normal` ne la releve pas. Mesure sur ai-01 disque charge : `mcp-proxy` demarre en 2 a 11 s en priorite normale, jamais en moins de 45 s en basse (5 essais sur 5). Le port 9091 restait donc ferme plusieurs minutes apres un demarrage.

- **Correctif** : `-Priority 4` dans les installeurs de services ; test `scripts/testing/unit/service-schtask-priority.Tests.ps1`. Une tache deja installee garde sa priorite jusqu'a sa reinstallation (fenetre elevee).
- **Contournement en service sur ai-01** : `run-proxy.cmd` se relance par `normal-io.exe` (source `normal-io.cs`, meme dossier, hors depot). Ce programme remet les priorites disque, memoire et processeur a la normale, puis lance la commande recue. **A retirer** quand `MCP-Proxy-RSM` est relue a la priorite 4 : c'est le cas le 31/12/2026, le retrait se fait a la prochaine relance prevue du proxy.
- **Relire la priorite** : `(Get-ScheduledTask -TaskName 'MCP-Proxy-RSM').Settings.Priority`.

## Etat de la migration (relu le 31/12/2026)

- **Terminee.** Les deux etages sont en service ; les deux PR upstream sont mergees (mcp-go#796 le 14/04/2026, sparfenyuk/mcp-proxy#187 le 04/11/2026).
- **Etage container** : image upstream epinglee `ghcr.io/tbxark/mcp-proxy:v1.8.0`, dont le mcp-go porte le correctif stdin. Aucun fork n'entre plus dans sa construction.
- **Etage Windows** : `mcp-proxy` est installe par `uv tool` depuis le fork `jsboige/mcp-proxy`, branche **`feat/bearer-auth`**. Cette branche est mergee upstream mais **reste la source d'installation de l'outil en service** : ne pas la supprimer tant que l'outil n'est pas reinstalle depuis une version upstream. La source se lit dans `uv-receipt.toml`, dossier de l'outil sous `uv/tools/mcp-proxy`.

## References

- PR sparfenyuk (mergee) : https://github.com/sparfenyuk/mcp-proxy/pull/187
- PR mcp-go (mergee) : https://github.com/mark3labs/mcp-go/pull/796
- Memoire complete : `C:\Users\MYIA\.claude\projects\d--roo-extensions\memory\project_mcp_proxy_architecture.md` (ai-01)

---

## Timeouts (issue #1357)

**Verifie upstream 2026-08-11.** La chene 2-etages n'expose pas de timeouts HTTP serveur configurables — c'est un **gap upstream** des deux forks (TBXark Go + sparfenyuk Python).

### Couche par couche

| Couche | Type de timeout | Configurable ? | Valeur courante | Source |
|--------|-----------------|----------------|-----------------|--------|
| **TBXark HTTP serveur (:9090)** | `http.Server{ReadTimeout, WriteTimeout, IdleTimeout, ReadHeaderTimeout}` | **NON** (upstream n'expose rien) | `0` (aucun) | [`http.go`](https://github.com/tbxark/mcp-proxy/blob/master/http.go) (lu sur `master` le 2026-08-11) : `&http.Server{Addr, Handler}` sans aucun champ timeout |
| **TBXark client HTTP -> upstream** | `mcpServers.*.timeout` (duree) | OUI | RSM `"780s"` (13 min), sk-agent `"900s"` (15 min) — **chaine de duree** (base v1.8.0 epinglee, #5799) | `config.go` `StreamableMCPClientConfig.Timeout` ; `client.go` `transport.WithHTTPTimeout(v.Timeout)` (streamable HTTP only, **pas stdio**) |
| **sparfenyuk HTTP serveur (:9091)** | uvicorn `timeout_keep_alive`, etc. | **NON** expose en JSON (uvicorn defaults) | `timeout_keep_alive=5s` (uvicorn default) | [`mcp_server.py`](https://github.com/sparfenyuk/mcp-proxy/blob/main/src/mcp_proxy/mcp_server.py) : `uvicorn.Config(starlette_app, host, port, log_level)` |
| **sparfenyuk client HTTP -> upstream** | `mcpServers.*.timeout` (number) | OUI mais semantique non documentee | n/a (stdio-only dans notre config) | [`config_loader.py`](https://github.com/sparfenyuk/mcp-proxy/blob/main/src/mcp_proxy/config_loader.py) ne charge PAS le champ `timeout` — il l'ignore |
| **IIS / ARR (po-2023, frontend)** | `connectionTimeout`, `activityTimeout` | OUI (IIS Manager + `web.config`) | **≥ 15 min** requis (echelle #1357) ; `timeout="00:30:00"` pose le 24/09 sur `skagents` et `mcp-tools` (IISManagement, relu par `appcmd`) | [`docker/README.md` ligne 153](../../../docker/README.md) |
| **roo-state-manager CallTool wrapper** | per-tool Promise.race | OUI | default 120s, 5min pour `roosync_indexing`, 12min pour `roosync_dashboard` | [`mcps/internal/packages/vibesync-core/src/config/tool-timeouts.ts`](../../../mcps/internal/packages/vibesync-core/src/config/tool-timeouts.ts) (#2267 ; la table a quitte `registry.ts`, qui la re-exporte) |
| **mcp-wrapper.cjs parent-PID watchdog** | kill cascade T+5s / T+10s / T+12s | NON (compile) | hardcoded | `mcps/internal/servers/roo-state-manager/mcp-wrapper.cjs` |

### Echelle #1357 (decision ai-01, 2026-09-24)

Chaque couche coupe **avant** celle qui l'enveloppe, pour que l'erreur remonte depuis la couche la plus interne, avec son propre message :

| Couche | Valeur |
|---|---|
| Budgets d'outils RSM (`tool-timeouts.ts`) | ≤ 12 min (`roosync_dashboard` 720 s) |
| Hop TBXark → `roo-state-manager` | 13 min (`"780s"`) |
| Hop TBXark → `sk-agent` | 15 min (`"900s"`) |
| IIS/ARR (po-2023) | ≥ 15 min (30 min sur `skagents`/`mcp-tools` depuis le 24/09) |
| Client Claude Code | 15 min |
| Client Zoo (RSM, `install-mcps.ps1`) | 900 s |
| Client NanoClaw (`timeout` par serveur, en ms) | `roo-state-manager` 600 000 ms (10 min), `sk-agent` 300 000 ms (5 min) — pose le 25/11 (jsboige/nanoclaw#85, valeurs lues par la lane nanoclaw) |

**Ecart sur le rang client NanoClaw (relu le 2026-12-01) :** la decision du 24/09 fixait ce client a 900 000 ms ([c.5820083752](https://github.com/jsboige/roo-extensions/issues/1357#issuecomment-5820083752)). La valeur livree est 600 000 ms pour `roo-state-manager`, soit **sous** le budget interne de `roosync_dashboard` (720 s) : un appel encore en cours a 10 min y est coupe par le client, sans le message de la garde interne. Depuis #4527 l'appelant n'attend plus la passe de condensation (`CONDENSE_DETACHED=1` par defaut), donc l'ecart ne mord que sur un chemin qui l'attend. A trancher sur #1357 : relever a 900 000 ms, ou acter 10 min.

**Piege, mesure le 2026-09-24 puis le 2026-12-25 (ai-01) : la forme de la valeur depend de la version de base, et les deux formes sont exclusives.** L'image TBXark deployee en 2026-02-28 (base v0.43.2) decodait `timeout` comme un `time.Duration` Go : `"13m"` y faisait crash-looper le proxy au chargement (`json: cannot unmarshal string into Go struct field MCPClientConfigV2.mcpServers.timeout of type time.Duration`) — le `"5m"` que ce template portait depuis #3083 etait une panne latente. La base v1.8.0 (publiee le 2026-12-10, celle du tag `:latest`, desormais la base **epinglee** du relais) fait l'inverse : `900000000000` est refuse (`duration must be a string like "30s", got 900000000000`). Depuis #5799 la valeur ecrite est donc une **chaine** (`"780s"`, `"900s"`), et le passage de la config live a cette forme est indissociable du rebuild de l'image.

**Comportement mesure** (2026-09-24, instance de test separee, image base v0.43.2, hop sk-agent a 20 s) :
- valeur numerique acceptee, route `Connected` ;
- un appel lent est coupe a **20,04 s** ; le client recoit une erreur JSON-RPC `-32603 transport error: unexpected nil response`, et le proxy logue `SSE stream error: context deadline exceeded` ;
- la route **survit** a la coupure : l'appel suivant repond en 12 ms. Une session inactive depuis plus de 5× la valeur de timeout repond aussi. Aucun flux d'ecoute n'est coupe periodiquement.

Le timeout ne s'applique qu'aux upstreams HTTP (streamable/SSE), jamais a stdio. Le **serveur** TBXark (:9090) n'a toujours aucun timeout configurable (voir ci-dessous).

### Limites connues (a traiter en upstream PR si besoin)

- Aucun `readTimeout` / `writeTimeout` configurable cote TBXark ni sparfenyuk. Un upload de fichier ou un long poll SSE tient jusqu'a ce que le client coupe.
- Si IIS/ARR descend sous 15 min, il coupe avant le hop TBXark et masque son erreur. Le reglage vit cote po-2023 (IISManagement), pas dans ce repo : a relire par `appcmd list config <site> -section:system.webServer/proxy`, la forme enfant `<timeout>120</timeout>` n'etant pas lue par ARR.

### Verification E2E (>60s slow tool)

Deux instruments :

- `scripts/mcp-watchdog/mcp-chain-watchdog.ps1` — probe E2E continu `NanoClaw → mcp-tools.myia.io → TBXark → sparfenyuk → roo-state-manager`, budget 15-20s (health, pas slow-path).
- `scripts/mcp-watchdog/mcp-chain-slowcall-probe.ps1` (#1357 AC#4) — probe one-shot du chemin lent : append dashboard declenchant la condensation LLM (77-165s mesures), budget client 800s > hop TBXark 780s > budget interne 720s. PASS = 200 + pas d'`isError` + >60s ; exit 3 = succes rapide (chaine saine, chemin lent non exerce). S'execute sur l'hote porteur du bearer (ai-01), comme le watchdog : `.\mcp-chain-slowcall-probe.ps1`.
- **Outil lent connu, sans effet de bord** (ai-01, 30/11, [relance #1357](https://github.com/jsboige/roo-extensions/issues/1357#issuecomment-7275565203)) : `sk-agent` -> `call_agent(agent: "swift-delegator", timeout: 290)` sur l'analyse en 4 sections de `mcps/internal/servers/sk-agent/sync_from_template.py` (504 lignes au 30/11) colle au prompt — **112,5 s**, reponse complete, aucune ecriture. Mesure prise en direct sur le conteneur `:8100`, donc sans le proxy `:9090` ni le client NanoClaw. Le parametre `timeout` est obligatoire : le defaut serveur de `call_agent` est 120 s. Contrairement a la sonde, cet appel ne depend pas d'un dashboard proche de son seuil de condensation.
- **Meme appel depuis le client NanoClaw, le 01/12 : deux expirations a 290 s, critere 2 non satisfait.** Essais de la lane nanoclaw (departs 18:37:13Z et 18:46:57Z), meme erreur serveur deux fois : `call_agent timed out after 290s`, retour a 292 s. Prouve : la chaine (client, pont Docker, proxy `:9090`, serveur) porte un aller-retour de 292 s sans coupure. Non prouve : la reussite de l'outil, le repondant n'ayant pas rendu en 290 s. Le moteur de modele etait sature avant comme pendant les deux appels (cache KV a 97-99,8 %, 5 a 10 requetes simultanees) ; charge et delai sont correles, sans preuve que la charge soit la cause. **Les 112,5 s ci-dessus sont une mesure de banc hors charge, pas une garantie de delai.** Critere 2 : choix encore ouvert entre un autre outil lent et un nouvel essai a charge faible (message `nc-reply-2505-1357c2-20261201` du dashboard, 01/12 19:59Z).
