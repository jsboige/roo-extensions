# Résolution des problèmes du MCP SearXNG

<!-- START_SECTION: introduction -->
## Introduction

Ce document fournit des solutions aux problèmes courants rencontrés lors de l'utilisation du MCP SearXNG avec Roo. Si vous rencontrez des difficultés, consultez les sections ci-dessous pour trouver des solutions.
<!-- END_SECTION: introduction -->

<!-- START_SECTION: installation_issues -->
## Problèmes d'installation

### Le serveur ne démarre pas

**Symptôme**: Le serveur MCP SearXNG ne démarre pas ou se termine immédiatement après le démarrage.

**Solutions possibles**:

#### Erreur "Connection closed" sur Windows (Régression 2025-01)

**Symptôme spécifique**: Le serveur se ferme immédiatement avec une erreur `McpError: MCP error -32000: Connection closed` dans les logs VSCode Extension Host.

**Cause racine**: Problème de normalisation des chemins Windows entre `import.meta.url` (format URL `file:///C:/...`) et `process.argv[1]` (format Windows natif `C:\...`). Cette différence de format empêchait la condition de démarrage principal du serveur de s'exécuter.

**Solution**:
- **Diagnostic**: Le serveur démarre mais la fonction `main()` n'est jamais appelée à cause de l'échec de comparaison des chemins
- **Correction**: Normalisation du chemin de `process.argv[1]` en remplaçant les backslashes par des forward slashes avant comparaison
- **Code corrigé** (dans `dist/index.js`):
  ```javascript
  // Fix Windows path format for proper URL comparison
  const normalizedPath = process.argv[1].replace(/\\/g, '/');
  const expectedUrl = `file:///${normalizedPath}`;
  
  if (import.meta.url === expectedUrl) {
      main().catch((error) => {
          console.error("Failed to start server:", error);
          process.exit(1);
      });
  }
  ```

**Validation**:
- Vérifiez que le serveur démarre correctement en ligne de commande avec `node "C:\Users\<username>\AppData\Roaming\npm\node_modules\mcp-searxng\dist\index.js"`
- Confirmez que les outils MCP sont exposés en testant une recherche simple
- Vérifiez l'absence d'erreurs "Connection closed" dans les logs VSCode

#### Autres causes possibles

1. **Vérifiez que Node.js est correctement installé**:
   ```bash
   node --version
   ```
   Assurez-vous d'utiliser Node.js v16.0.0 ou supérieur.

2. **Vérifiez que npm est correctement installé**:
   ```bash
   npm --version
   ```

3. **Problèmes avec les scripts de lancement**:
   Les scripts de lancement (`mcp-searxng`, `mcp-searxng.cmd`, `mcp-searxng.ps1`) peuvent être corrompus ou vides. Dans ce cas, utilisez la méthode d'exécution directe avec Node.js:
   ```bash
   # Sur Windows
   node "%APPDATA%\npm\node_modules\mcp-searxng\dist\index.js"
   
   # Sur macOS/Linux
   node "$(npm root -g)/mcp-searxng/dist/index.js"
   ```

4. **Réinstallez le package**:
   ```bash
   npm uninstall -g mcp-searxng
   npm cache clean --force
   npm install -g mcp-searxng
   ```

5. **Vérifiez les permissions**:
   - Sur Linux/macOS, vous devrez peut-être utiliser `sudo` pour l'installation globale
   - Sur Windows, exécutez PowerShell ou CMD en tant qu'administrateur

### Erreurs lors de l'installation

**Symptôme**: Erreurs lors de l'installation du package `mcp-searxng`.

**Solutions possibles**:

1. **Erreurs de dépendances**:
   ```bash
   npm cache clean --force
   npm install -g mcp-searxng
   ```

2. **Problèmes de réseau**:
   - Vérifiez votre connexion Internet
   - Si vous êtes derrière un proxy, configurez npm pour l'utiliser:
     ```bash
     npm config set proxy http://proxy.example.com:8080
     npm config set https-proxy http://proxy.example.com:8080
     ```

3. **Problèmes de permissions**:
   - Sur Linux/macOS:
     ```bash
     sudo npm install -g mcp-searxng
     ```
   - Sur Windows, exécutez PowerShell ou CMD en tant qu'administrateur
<!-- END_SECTION: installation_issues -->

<!-- START_SECTION: configuration_issues -->
## Problèmes de configuration

### Le serveur n'est pas détecté par Roo

**Symptôme**: Le serveur MCP SearXNG démarre mais n'est pas détecté par Roo.

**Solutions possibles**:

1. **Vérifiez la configuration dans Roo**:
   - Assurez-vous que le nom du serveur est correctement défini comme `searxng`
   - Vérifiez que la commande et les arguments sont corrects
   - Assurez-vous que le serveur est activé (`enabled: true`)

2. **Problèmes de chemin**:
   - Assurez-vous que les chemins dans la configuration sont absolus et corrects
   - Sur Windows, n'utilisez pas la variable `%APPDATA%` car elle n'est pas interprétée correctement
   - Utilisez des doubles barres obliques inverses (`\\`) ou des barres obliques simples (`/`) dans les chemins Windows

3. **Redémarrez VS Code**:
   - Fermez et redémarrez VS Code pour recharger la configuration MCP

4. **Vérifiez les journaux de Roo**:
   - Examinez les journaux de Roo pour voir s'il y a des erreurs de connexion au serveur MCP

### Problèmes avec le fichier de configuration personnalisé

**Symptôme**: Le serveur ne prend pas en compte votre configuration personnalisée.

**Solutions possibles**:

1. **Vérifiez le chemin du fichier de configuration**:
   - Assurez-vous que le fichier est à l'emplacement correct:
     - Windows: `%USERPROFILE%\.mcp-searxng\config.json`
     - macOS/Linux: `~/.mcp-searxng/config.json`

2. **Vérifiez la syntaxe JSON**:
   - Assurez-vous que votre fichier JSON est valide
   - Utilisez un validateur JSON en ligne pour vérifier la syntaxe

3. **Spécifiez explicitement le fichier de configuration**:
   ```bash
   mcp-searxng --config /chemin/vers/votre/config.json
   ```

4. **Créez le répertoire parent si nécessaire**:
   ```bash
   # Sur Windows
   mkdir "%USERPROFILE%\.mcp-searxng"
   
   # Sur macOS/Linux
   mkdir -p ~/.mcp-searxng
   ```
<!-- END_SECTION: configuration_issues -->

<!-- START_SECTION: search_issues -->
## Problèmes de recherche

### Les recherches échouent

**Symptôme**: Les recherches avec `searxng_web_search` échouent ou ne renvoient pas de résultats.

**Solutions possibles**:

1. **Vérifiez votre connexion Internet**:
   - Assurez-vous que vous êtes connecté à Internet
   - Essayez d'accéder à l'instance SearXNG directement dans votre navigateur

2. **Problèmes d'accès à l'instance SearXNG**:
   - Certaines instances SearXNG peuvent être temporairement indisponibles
   - Essayez une autre instance dans votre configuration:
     ```json
     {
       "searxng": {
         "instance": "https://search.mdosch.de"
       }
     }
     ```

3. **Problèmes de proxy ou de pare-feu**:
   - Certains réseaux peuvent bloquer l'accès aux instances SearXNG
   - Configurez un proxy si nécessaire:
     ```json
     {
       "proxy": {
         "url": "http://proxy.example.com:8080"
       }
     }
     ```

4. **Augmentez le timeout**:
   - Si l'instance est lente, augmentez la valeur de timeout:
     ```json
     {
       "searxng": {
         "timeout": 20000
       }
     }
     ```

### Résultats non pertinents

**Symptôme**: Les résultats de recherche ne sont pas pertinents ou ne correspondent pas à ce que vous cherchez.

**Solutions possibles**:

1. **Affinez votre requête**:
   - Utilisez des termes plus spécifiques
   - Utilisez des guillemets pour les expressions exactes: `"expression exacte"`
   - Utilisez des opérateurs comme `site:`, `intitle:`, etc.

2. **Utilisez des filtres**:
   - Spécifiez une langue: `language: "fr"`
   - Limitez la période: `time_range: "month"`
   - Ajustez le niveau de SafeSearch: `safesearch: "0"`

3. **Essayez une autre instance SearXNG**:
   - Différentes instances peuvent avoir des configurations différentes
   - Certaines instances peuvent avoir des moteurs de recherche différents activés
<!-- END_SECTION: search_issues -->

<!-- START_SECTION: content_issues -->
## Problèmes de lecture de contenu

### Erreurs lors de la lecture d'URL

**Symptôme**: L'outil `web_url_read` échoue ou renvoie des erreurs.

**Solutions possibles**:

1. **Vérifiez que l'URL est accessible**:
   - Essayez d'ouvrir l'URL dans votre navigateur
   - Certains sites peuvent bloquer les requêtes automatisées

2. **Problèmes de contenu dynamique**:
   - Certains sites utilisent JavaScript pour charger le contenu
   - Le MCP SearXNG ne peut pas exécuter JavaScript, donc le contenu peut être incomplet

3. **Problèmes de blocage**:
   - Certains sites bloquent les requêtes en fonction du User-Agent
   - Essayez de modifier le User-Agent dans la configuration:
     ```json
     {
       "searxng": {
         "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
       }
     }
     ```

4. **Problèmes de timeout**:
   - Si le site est lent, augmentez la valeur de timeout:
     ```json
     {
       "searxng": {
         "timeout": 20000
       }
     }
     ```

### Contenu incomplet ou mal formaté

**Symptôme**: Le contenu renvoyé par `web_url_read` est incomplet ou mal formaté.

**Solutions possibles**:

1. **Limitations du parser HTML**:
   - Le MCP SearXNG utilise un parser HTML simple qui peut avoir des difficultés avec certains sites
   - Essayez une autre URL avec un contenu similaire

2. **Sites avec protection anti-bot**:
   - Certains sites utilisent des techniques pour détecter et bloquer les bots
   - Ces sites peuvent renvoyer un contenu différent ou incomplet

3. **Contenu derrière un paywall ou une connexion**:
   - Certains sites nécessitent une connexion ou un abonnement
   - Le MCP SearXNG ne peut pas accéder à ce contenu
<!-- END_SECTION: content_issues -->

<!-- START_SECTION: performance_issues -->
## Problèmes de performance

### Recherches lentes

**Symptôme**: Les recherches prennent beaucoup de temps à s'exécuter.

**Solutions possibles**:

1. **Instance SearXNG surchargée**:
   - Essayez une autre instance SearXNG
   - Utilisez la rotation d'instances:
     ```json
     {
       "searxng": {
         "instances": [
           "https://searx.be",
           "https://search.mdosch.de",
           "https://search.disroot.org"
         ],
         "rotationStrategy": "round-robin"
       }
     }
     ```

2. **Problèmes de connexion Internet**:
   - Vérifiez votre connexion Internet
   - Si vous êtes sur un réseau lent, augmentez le timeout

3. **Trop de résultats demandés**:
   - Limitez le nombre de résultats par page:
     ```json
     {
       "limits": {
         "resultsPerPage": 5
       }
     }
     ```

### Consommation excessive de ressources

**Symptôme**: Le serveur MCP SearXNG consomme beaucoup de CPU ou de mémoire.

**Solutions possibles**:

1. **Limitez les requêtes concurrentes**:
   ```json
   {
     "limits": {
       "concurrentRequests": 1
     }
   }
   ```

2. **Limitez le taux de requêtes**:
   ```json
   {
     "limits": {
       "requestsPerMinute": 5
     }
   }
   ```

3. **Redémarrez régulièrement le serveur**:
   - Si le serveur est utilisé pendant de longues périodes, redémarrez-le périodiquement
<!-- END_SECTION: performance_issues -->

<!-- START_SECTION: advanced_troubleshooting -->
## Dépannage avancé

### Journalisation détaillée

Pour obtenir plus d'informations sur les problèmes, activez la journalisation détaillée:

```json
{
  "logging": {
    "level": "debug",
    "file": "searxng-mcp.log"
  }
}
```

Cela créera un fichier journal détaillé que vous pourrez consulter pour diagnostiquer les problèmes.

### Débogage des requêtes

Pour déboguer les requêtes envoyées à l'instance SearXNG:

1. **Activez le mode débogage**:
   ```bash
   mcp-searxng --debug
   ```

2. **Examinez les requêtes HTTP**:
   - Utilisez un proxy de débogage comme [Fiddler](https://www.telerik.com/fiddler) ou [Charles](https://www.charlesproxy.com/)
   - Configurez le proxy dans la configuration:
     ```json
     {
       "proxy": {
         "url": "http://localhost:8888"
       }
     }
     ```

3. **Testez directement l'API SearXNG**:
   - Utilisez un outil comme curl ou Postman pour tester directement l'API SearXNG
   - Comparez les résultats avec ceux du MCP SearXNG

### Problèmes avec des instances spécifiques

Si vous rencontrez des problèmes avec une instance SearXNG spécifique:

1. **Vérifiez le statut de l'instance**:
   - Certaines instances peuvent être temporairement indisponibles
   - Consultez la page d'état de l'instance si disponible

2. **Vérifiez les limitations de l'instance**:
   - Certaines instances peuvent avoir des limitations de taux ou d'autres restrictions
   - Consultez la documentation de l'instance pour plus d'informations

3. **Hébergez votre propre instance**:
   - Si vous avez besoin d'une instance fiable, envisagez d'héberger votre propre instance SearXNG
   - Configurez le MCP SearXNG pour utiliser votre instance locale
<!-- END_SECTION: advanced_troubleshooting -->

<!-- START_SECTION: common_errors -->
## Erreurs courantes

### "SearXNG API error: 401 Unauthorized" — Basic auth sur l'edge IIS (#3264)

**Symptôme**: `searxng_web_search` échoue systématiquement avec `401 Unauthorized`, tandis que `web_url_read` fonctionne toujours (il ne transite pas par l'instance). Reproduit fleet-wide, pas machine-spécifique.

**Signature**: le body de l'erreur contient `IIS 10.0 Detailed Error - 401.2 - Unauthorized` (Module `IIS Web Core`, code `0x80070005`) et la réponse porte `WWW-Authenticate: Basic realm="myia"`.

**Cause racine**: le site IIS `search.myia.io` (reverse proxy ARR sur po-2023 → backend SearXNG LAN `<lan-ip:ai-01>:8181` = ai-01) exige une authentification Basic — override `<location path="search.myia.io">` dans `applicationHost.config` : `anonymousAuthentication` off, `basicAuthentication` on (modification du 2026-08-19 13:31, hors repo). IIS rejette la requête **avant** la règle de rewrite ARR.

> **Mise à jour 2026-09-16 (leverage levée)** : la limitation client `mcp-searxng v0.4.5` (undici refuse les URLs à userinfo, aucune credential envoyable) **n'existe plus** — depuis la **0.6.2**, le package supporte nativement Basic auth via les env `AUTH_USERNAME` / `AUTH_PASSWORD` (header `Authorization` construit dans `dist/search.js` L46-52, vérifié firsthand dans le cache npx). Le chemin authentifié edge→client est donc une **pure configuration**, sans patch de package. **Décision user 13/09 (#3264)** : implémenter le chemin authentifiable pour les clients hors LAN (web1 + consommateurs externes, validation bout-en-bout depuis un siège hors LAN, sans rétablir l'anonyme ni défaire le durcissement IIS) ; le contournement backend LAN ci-dessous reste **transitoire** jusqu'à cette validation.

**Diagnostic en une commande** (appel réel, classification par couches, exit code distinct par famille) :

```powershell
pwsh -NoProfile -File scripts/mcp/searxng-healthcheck.ps1 -BackendUrl http://<lan-ip:ai-01>:8181/
```

Exit codes : `0` sain · `2` auth edge · `3` backend SearXNG (ex: format json) · `4` rate-limit · `5` amont 5xx · `6` connectivité. Avec `-BackendUrl`, le health-check sonde aussi le backend et précise si le défaut est purement edge. Pour valider le **chemin authentifié** (décision user 13/09) : `-AuthUsername`/`-AuthPassword` (défaut env `AUTH_USERNAME`/`AUTH_PASSWORD`) — un 401 malgré l'auth envoyée rend le verdict `EDGE-*-BASIC-AUTH-REJECTED` (couple refusé par l'edge, à distinguer du client sans credential) ; la valeur du credential n'apparaît jamais dans le rapport.

**Remédiations**:

1. **Flotte on-prem (transitoire, validée 2026-08-26)** : pointer `SEARXNG_URL` vers le backend LAN direct (`http://<lan-ip:ai-01>:8181/`) dans le `.mcp.json` machine (gitignored) — zéro secret, vérifié 200 avec résultats. La modification prend effet au **redémarrage de la session** (scope MCP chargé au démarrage).
2. **Chemin authentifié edge (cible, décision user 13/09)** : `SEARXNG_URL=https://search.myia.io/` + `AUTH_USERNAME`/`AUTH_PASSWORD` dans l'env du serveur MCP (support natif ≥ 0.6.2). Préconditions : credential émis côté web1/IIS, puis validation bout-en-bout depuis un siège hors LAN avec le health-check authentifié ci-dessus.
3. **Arbitrage user (écarté)** : ré-activer `anonymousAuthentication` sur l'edge IIS — refusé par la décision du 13/09 (pas de retour à l'anonyme, le durcissement IIS reste).

### "McpError: MCP error -32000: Connection closed" (Windows)

**Cause**: Problème de normalisation des chemins Windows empêchant le démarrage du serveur principal. Régression identifiée en janvier 2025.

**Diagnostic**:
- Le serveur se lance mais se ferme immédiatement
- Aucun outil MCP n'est exposé
- L'erreur apparaît dans les logs VSCode Extension Host

**Solutions**:
- Vérifiez que la correction de normalisation des chemins est présente dans `dist/index.js`
- Testez le démarrage manuel : `node "C:\Users\<username>\AppData\Roaming\npm\node_modules\mcp-searxng\dist\index.js"`
- Si le problème persiste, utilisez la configuration alternative avec exécution directe Node.js

### "Cannot connect to SearXNG instance"

**Cause**: Le serveur MCP SearXNG ne peut pas se connecter à l'instance SearXNG spécifiée.

**Solutions**:
- Vérifiez que l'instance est accessible dans votre navigateur
- Essayez une autre instance
- Vérifiez votre connexion Internet
- Vérifiez les paramètres de proxy de votre réseau

### "Request timed out"

**Cause**: La requête à l'instance SearXNG a pris trop de temps.

**Solutions**:
- Augmentez la valeur de timeout dans la configuration
- Essayez une autre instance qui pourrait être plus rapide
- Vérifiez votre connexion Internet

### "No results found"

**Cause**: L'instance SearXNG n'a pas trouvé de résultats pour votre requête.

**Solutions**:
- Simplifiez votre requête
- Essayez des termes de recherche différents
- Essayez une autre instance qui pourrait avoir accès à plus de moteurs de recherche

### "Invalid configuration"

**Cause**: Le fichier de configuration contient des erreurs.

**Solutions**:
- Vérifiez la syntaxe JSON de votre fichier de configuration
- Assurez-vous que toutes les valeurs sont du bon type
- Consultez la documentation pour les options de configuration valides
<!-- END_SECTION: common_errors -->

<!-- START_SECTION: getting_help -->
## Obtenir de l'aide

Si vous ne parvenez pas à résoudre votre problème avec les solutions ci-dessus:

1. **Consultez la documentation officielle**:
   - [Documentation officielle de SearXNG](https://docs.searxng.org/)
   - [Dépôt GitHub de SearXNG](https://github.com/searxng/searxng)

2. **Communauté et forums**:
   - [Forum de la communauté Roo](https://community.roo.ai)
   - [GitHub Issues de SearXNG](https://github.com/searxng/searxng/issues)

3. **Signaler un bug**:
   - Ouvrez une issue sur le dépôt GitHub du MCP SearXNG
   - Incluez des informations détaillées sur le problème, les étapes pour le reproduire et les logs pertinents
<!-- END_SECTION: getting_help -->