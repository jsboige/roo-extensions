#!/usr/bin/env node
// guard-agent-isolation — garde PreToolUse : refuse d'avance `isolation: "worktree"`
// ou `isolation: "remote"` quand la session tourne sous un lecteur Windows en
// minuscule (#4934).
//
// Origine : sous-agents refuses par le garde Git de Claude Code. Le client compare
// le chemin demande (`d:\...`, issu du dossier de travail que l'extension VS Code
// derive en minuscules) au toplevel que Git resout (`D:/...`) sans ignorer la
// casse, et refuse le worktree d'isolation APRES l'avoir cree sur disque (mesures
// #4934 : 139 worktrees d'agent laisses le 26/11 ; 184 refus en 7 jours sur
// ai-01, 94 % des erreurs de l'outil Agent, mesure tool_usage_stats du 30/11).
// Depuis VS Code, la majuscule est inatteignable (mesure ai-01 du 29/11) : la
// parade est de ne pas demander l'isolation sur ces sessions.
//
// Le hook PreToolUse passe AVANT la provision du worktree (etabli par la source
// du client, mesure myia-web2 du 29/11) : le refus ici ne laisse rien sur disque.
//
// Contrat (modele : guard-bash-composite, #4243) :
//   - stdin   : le payload JSON du PreToolUse (tool_name / tool_input / cwd)
//   - stdout  : rien, sauf la reecriture d'un agent epingle (ci-dessous)
//   - stderr  : le motif du refus + la reecriture attendue (remonte au modele)
//   - exit 2  : REFUS si outil Agent (ou Task, ancien nom) avec
//               tool_input.isolation === "worktree" ou "remote" et un cwd de
//               session qui commence par une lettre de lecteur minuscule
//               (`d:\`, `c:/`)
//   - exit 0  : laisser passer — y compris sur erreur de parse (FAIL-OPEN :
//               un hook casse ne doit jamais couper l'outil)
//
// `isolation: "remote"` est DANS le perimetre (proposition po-2025:CoursIA-2 du
// 02/12, a trancher par roo-extensions proprietaire du hook) : quand le mode
// remote est indisponible (pas de login claude.ai, ou feature gate off), le
// client retombe sur `worktree` ("falling back to isolation:'worktree'", lu
// dans claude.exe 2.1.332, web1 02/12) — meme garde Git, meme refus, meme
// worktree laisse sur disque. Limite : sur un siege ou le mode remote est
// reellement disponible, la garde refuse un appel qui aurait passe ;
// AGENT_ISOLATION_GUARD=0 rend la main.
//
// Hors perimetre : les sessions en majuscule (`D:\`), ou l'isolation fonctionne
// (controle positif po-2023).
//
// Cablage (detail : docs/harness/reference/agent-isolation-guard.md) :
//   canon .claude/configs/settings.template.json -> hooks.PreToolUse
//   -> matcher "Agent|Task" -> node <repo>/scripts/hooks/guard-agent-isolation.js
//
// Rollback : AGENT_ISOLATION_GUARD=0 desactive la garde (env, defaut actif).
//
// Agents epingles (#5089 G1c) : `sol`, `terra` et `luna` fixent leur modele dans
// leur definition ; un `model` passe a l'appel l'ecrase. Un parent servi par
// OpenAI remplit les champs optionnels de l'outil Agent (`model: "sonnet"`, une
// valeur d'`isolation`) a chaque appel, meme quand on le lui interdit (mesure
// ai-01 du 04/12, parent `gpt-6-luna`, 2 appels sur 2) : l'appel retombe sur la
// chaine Sonnet, et sous un lecteur en minuscule la garde le refuse en boucle
// (~28 essais refuses, aucun abouti). Pour ces trois agents, au lieu de refuser :
//   - `model` est retire (toujours) ;
//   - `isolation` est retiree la ou la garde l'aurait refusee -- la reecriture
//     que le message de refus prescrit -- et le brief recoit une ligne qui
//     interdit d'ecrire hors d'un worktree qu'il nomme ;
//   - stdout porte `updatedInput` (permissionDecision "allow"), exit 0.
// Les hooks PreToolUse voient tous l'entree d'ORIGINE (ils tournent en
// parallele) : cette reecriture doit vivre ici, sinon le refus passe avant.
// Rollback : AGENT_PIN_STRIP=0 rend aux agents epingles le traitement commun.

const LOWER_DRIVE = /^[a-z]:[\\/]/;
// Les deux valeurs que prend `isolation` (schema de l'outil Agent) : `remote`
// est refuse comme `worktree` parce que le client le fait retomber dessus.
const GUARDED_ISOLATION = ["worktree", "remote"];
// Agents globaux dont la definition epingle le modele (#5089, rx#5093).
const PINNED_AGENTS = ["sol", "terra", "luna"];
const NO_WRITE_NOTE =
  "\n\n[guard-agent-isolation #4934/#5089] L'isolation demandee a ete retiree (lecteur en minuscule) : " +
  "tu tournes dans le checkout de l'appelant. N'ecris aucun fichier, sauf dans un worktree que ce brief nomme.";

// La reecriture d'un appel a un agent epingle, ou null s'il n'y a rien a retirer.
function pinnedRewrite(input, isolationRefused) {
  const dropModel = Object.prototype.hasOwnProperty.call(input, "model");
  if (!dropModel && !isolationRefused) return null;
  const out = { ...input };
  delete out.model;
  if (isolationRefused) {
    delete out.isolation;
    out.prompt = String(out.prompt || "") + NO_WRITE_NOTE;
  }
  return out;
}

function blockReason(cwd, isolation) {
  const lines = ["guard-agent-isolation (#4934) : `isolation: \"" + isolation + "\"` refuse d'avance."];
  if (isolation === "remote") {
    lines.push(
      "Sans login claude.ai (ou feature gate off), le client fait retomber `remote` sur `worktree` :",
      "meme garde Git, meme refus."
    );
  }
  lines.push(
    "La session tourne sous `" + cwd.slice(0, 3) + "` (lecteur en minuscule) : le garde Git du client",
    "refuse ce worktree pour un ecart de casse (`D:/` contre `d:\\`), apres l'avoir cree sur disque.",
    "Relancer le MEME appel Agent SANS le parametre `isolation`. Si le sous-agent doit ecrire,",
    "creer d'abord un worktree (`git worktree add <chemin> -b <branche>`) et lui passer ce chemin",
    "dans le prompt ; sinon lui interdire d'ecrire."
  );
  return lines.join("\n");
}

let d = "";
process.stdin.on("data", (c) => (d += c));
process.stdin.on("end", () => {
  try {
    const payload = JSON.parse(d) || {};
    if (payload.tool_name !== "Agent" && payload.tool_name !== "Task") process.exit(0);
    const input = payload.tool_input || {};
    const isolation = input.isolation;
    const cwd = String(payload.cwd || process.cwd());
    const refused =
      process.env.AGENT_ISOLATION_GUARD !== "0" && GUARDED_ISOLATION.includes(isolation) && LOWER_DRIVE.test(cwd);
    if (process.env.AGENT_PIN_STRIP !== "0" && PINNED_AGENTS.includes(input.subagent_type)) {
      const rewritten = pinnedRewrite(input, refused);
      if (rewritten) {
        const dropped = Object.keys(input).filter((k) => !(k in rewritten));
        process.stdout.write(
          JSON.stringify({
            hookSpecificOutput: {
              hookEventName: "PreToolUse",
              permissionDecision: "allow",
              permissionDecisionReason:
                "guard-agent-isolation (#5089) : `" + dropped.join("`, `") + "` retire(s) pour l'agent epingle `" +
                input.subagent_type + "`",
              updatedInput: rewritten,
            },
          }),
          () => process.exit(0) // sortir une fois stdout vide (pipe asynchrone selon la plateforme)
        );
        return;
      }
      process.exit(0);
    }
    if (refused) {
      process.stderr.write(blockReason(cwd, isolation));
      process.exit(2);
    }
    process.exit(0);
  } catch (e) {
    // FAIL-OPEN : payload illisible = laisser passer.
    process.exit(0);
  }
});
