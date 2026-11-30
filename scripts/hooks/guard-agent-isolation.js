#!/usr/bin/env node
// guard-agent-isolation — garde PreToolUse : refuse d'avance `isolation: "worktree"`
// quand la session tourne sous un lecteur Windows en minuscule (#4934).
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
//   - stdout  : rien
//   - stderr  : le motif du refus + la reecriture attendue (remonte au modele)
//   - exit 2  : REFUS si outil Agent (ou Task, ancien nom) avec
//               tool_input.isolation === "worktree" et un cwd de session qui
//               commence par une lettre de lecteur minuscule (`d:\`, `c:/`)
//   - exit 0  : laisser passer — y compris sur erreur de parse (FAIL-OPEN :
//               un hook casse ne doit jamais couper l'outil)
//
// Hors perimetre : `isolation: "remote"` (echec distinct, #4934 §Rapporte) ;
// les sessions en majuscule (`D:\`), ou l'isolation fonctionne (controle
// positif po-2023).
//
// Cablage (detail : docs/harness/reference/agent-isolation-guard.md) :
//   canon .claude/configs/settings.template.json -> hooks.PreToolUse
//   -> matcher "Agent|Task" -> node <repo>/scripts/hooks/guard-agent-isolation.js
//
// Rollback : AGENT_ISOLATION_GUARD=0 desactive la garde (env, defaut actif).

const LOWER_DRIVE = /^[a-z]:[\\/]/;

function blockReason(cwd) {
  return [
    "guard-agent-isolation (#4934) : `isolation: \"worktree\"` refuse d'avance.",
    "La session tourne sous `" + cwd.slice(0, 3) + "` (lecteur en minuscule) : le garde Git du client",
    "refuse ce worktree pour un ecart de casse (`D:/` contre `d:\\`), apres l'avoir cree sur disque.",
    "Relancer le MEME appel Agent SANS le parametre `isolation`. Si le sous-agent doit ecrire,",
    "creer d'abord un worktree (`git worktree add <chemin> -b <branche>`) et lui passer ce chemin",
    "dans le prompt ; sinon lui interdire d'ecrire.",
  ].join("\n");
}

let d = "";
process.stdin.on("data", (c) => (d += c));
process.stdin.on("end", () => {
  try {
    if (process.env.AGENT_ISOLATION_GUARD === "0") process.exit(0);
    const payload = JSON.parse(d) || {};
    if (payload.tool_name !== "Agent" && payload.tool_name !== "Task") process.exit(0);
    const isolation = (payload.tool_input || {}).isolation;
    if (isolation !== "worktree") process.exit(0);
    const cwd = String(payload.cwd || process.cwd());
    if (LOWER_DRIVE.test(cwd)) {
      process.stderr.write(blockReason(cwd));
      process.exit(2);
    }
    process.exit(0);
  } catch (e) {
    // FAIL-OPEN : payload illisible = laisser passer.
    process.exit(0);
  }
});
