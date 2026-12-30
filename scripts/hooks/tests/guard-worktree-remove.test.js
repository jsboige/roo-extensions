#!/usr/bin/env node
// Tests du hook guard-worktree-remove (#5964) — sans dependance, lances par `node`.
//
//   node scripts/hooks/tests/guard-worktree-remove.test.js     # exit 0 = tout vert
//
// Depot JETABLE cree pour la suite (os.tmpdir(), git reel, npm reel) : des
// worktree attaches a un depot, des jonctions dont la cible est HORS du
// worktree, et le lien de workspace que `npm install` fabrique. Chaque cas
// pipe un payload PreToolUse reel (spawnSync du VRAI hook) et verifie le
// code de sortie. Les quatre criteres d'acceptation de #5964 ont chacun
// leur contre-epreuve : un refus sans lien, un passage avec lien, un blocage
// sur une cible illisible ou un passage muet sur une garde en erreur font
// rougir la suite.

const { spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const HOOK = path.join(__dirname, "..", "guard-worktree-remove.js");
const IS_WIN = process.platform === "win32";

let failures = 0;
let assertions = 0;
let skips = 0;

function check(name, cond, detail) {
  assertions += 1;
  if (cond) {
    console.log("  ok   " + name);
  } else {
    failures += 1;
    console.log("  FAIL " + name + (detail ? " -- " + detail : ""));
  }
}

function skip(name, why) {
  skips += 1;
  console.log("  SKIP " + name + " -- " + why);
}

// --- Depot jetable ----------------------------------------------------------

const ROOT = fs.mkdtempSync(path.join(os.tmpdir(), "guard-worktree-remove-"));
const REPO = path.join(ROOT, "repo");
// Cible des jonctions : HORS de tout worktree. Rien ici ne doit disparaitre.
const OUTSIDE = path.join(ROOT, "outside");
const VICTIM = path.join(OUTSIDE, "victim.txt");
const WT_CLEAN = path.join(ROOT, "wt-clean");
const WT_CLEAN_REAL = path.join(ROOT, "wt-clean-real");
const WT_JUNCTION = path.join(ROOT, "wt-junction");
const WT_SPACED = path.join(ROOT, "wt junction");
const WT_NPM = path.join(ROOT, "wt-npm");
const WT_LOOP = path.join(ROOT, "wt-loop");
const WT_ALIAS = path.join(ROOT, "wt-alias");
const WT_SYM = path.join(ROOT, "wt-sym");
const WT_MANY = path.join(ROOT, "wt-many");

const GIT_ENV = {
  GIT_CONFIG_NOSYSTEM: "1",
  GIT_CONFIG_GLOBAL: path.join(ROOT, ".gitconfig-global"),
  GIT_AUTHOR_NAME: "guard-test",
  GIT_AUTHOR_EMAIL: "guard-test@example.invalid",
  GIT_COMMITTER_NAME: "guard-test",
  GIT_COMMITTER_EMAIL: "guard-test@example.invalid",
};

const createdLinks = [];

function git(args, cwd) {
  return spawnSync("git", args, { cwd: cwd || REPO, env: { ...process.env, ...GIT_ENV }, encoding: "utf8" });
}

let worktreeSeq = 0;

function mkWorktree(dir) {
  // Une branche par worktree : deux dossiers dont le nom ne differe que par
  // un espace ne partagent pas la meme.
  worktreeSeq += 1;
  const r = git(["worktree", "add", "-q", dir, "-b", "wt/fixture-" + worktreeSeq]);
  if (r.status !== 0) throw new Error("fixture: git worktree add " + dir + " -> " + r.stderr);
  return dir;
}

// Jonction (lien symbolique de repertoire sur POSIX). On ne suit jamais la
// cible : on la note pour le menage de fin de suite.
function mkLink(target, link) {
  fs.mkdirSync(path.dirname(link), { recursive: true });
  fs.symlinkSync(target, link, "junction");
  createdLinks.push(link);
  return link;
}

fs.writeFileSync(GIT_ENV.GIT_CONFIG_GLOBAL, "");
fs.mkdirSync(OUTSIDE, { recursive: true });
fs.writeFileSync(VICTIM, "hors du worktree : doit survivre a toute la suite\n");
fs.mkdirSync(path.join(OUTSIDE, "deep"), { recursive: true });
fs.writeFileSync(path.join(OUTSIDE, "deep", "x.txt"), "x\n");
// Un lien DANS la cible : la garde ne doit ni le traverser ni le nommer.
mkLink(path.join(OUTSIDE, "deep"), path.join(OUTSIDE, "inner-link"));

fs.mkdirSync(REPO, { recursive: true });
let r = git(["init", "-q", "-b", "main"]);
if (r.status !== 0) throw new Error("fixture: git init -> " + r.stderr);
fs.writeFileSync(path.join(REPO, "a.txt"), "a\n");
git(["add", "a.txt"]);
r = git(["commit", "-q", "-m", "init"]);
if (r.status !== 0) throw new Error("fixture: git commit -> " + r.stderr);

// --- Appel du VRAI hook ------------------------------------------------------

// L'environnement du poste qui lance la suite ne doit pas influencer les cas
// (WORKTREE_REMOVE_GUARD=0 rendrait tout vert a faux).
const BASE_ENV = { ...process.env, ...GIT_ENV };
delete BASE_ENV.WORKTREE_REMOVE_GUARD;
delete BASE_ENV.WORKTREE_REMOVE_GUARD_BUDGET_MS;

function callRaw(payload, env, cwd) {
  const t0 = Date.now();
  const p = spawnSync(process.execPath, [HOOK], {
    input: payload,
    encoding: "utf8",
    env: { ...BASE_ENV, ...(env || {}) },
    cwd: cwd,
  });
  return { code: p.status, stderr: p.stderr || "", stdout: p.stdout || "", ms: Date.now() - t0 };
}

function call(toolName, command, opts) {
  const o = opts || {};
  const input = { command };
  if (o.file_path !== undefined) input.file_path = o.file_path;
  return callRaw(
    JSON.stringify({
      session_id: "s",
      hook_event_name: "PreToolUse",
      cwd: o.cwd || ROOT,
      tool_name: toolName,
      tool_input: input,
    }),
    o.env
  );
}

const fwd = (p) => p.split(path.sep).join("/");
const q = (p) => '"' + fwd(p) + '"';
const norm = (s) => s.split(path.sep).join("/");
// La commande qui compte les liens a la main : presente dans chaque message
// non bloquant et dans le refus par prudence.
const RECOUNT = /Get-ChildItem -LiteralPath .*-Recurse -Force -Attributes ReparsePoint/;
const LINKED_PKG = /wt-junction\/node_modules\/linked-pkg/;

function warnContext(res) {
  try {
    return JSON.parse(res.stdout).hookSpecificOutput || null;
  } catch (e) {
    return null;
  }
}

function passes(res, name) {
  check(
    "passe (sans rien dire): " + name,
    res.code === 0 && res.stdout === "" && res.stderr === "",
    "exit=" + res.code + " stderr=" + res.stderr + " stdout=" + res.stdout
  );
}

function refuses(res, name, pattern) {
  check(
    "refuse: " + name,
    res.code === 2 &&
      res.stdout === "" &&
      /guard-worktree-remove \(#5964\) : REFUS/.test(res.stderr) &&
      (pattern === undefined || pattern.test(norm(res.stderr))),
    "exit=" + res.code + " stderr=" + res.stderr + " stdout=" + res.stdout
  );
}

function warns(res, name, pattern) {
  const ctx = warnContext(res);
  check(
    "avertit sans bloquer: " + name,
    res.code === 0 &&
      res.stderr === "" &&
      ctx !== null &&
      ctx.hookEventName === "PreToolUse" &&
      typeof ctx.additionalContext === "string" &&
      /avertissement, non bloquant/.test(ctx.additionalContext) &&
      (pattern === undefined || pattern.test(ctx.additionalContext)),
    "exit=" + res.code + " stderr=" + res.stderr + " stdout=" + res.stdout
  );
}

try {
  // =========================================================================
  // 1. Jonction dans node_modules, cible HORS du worktree  ->  REFUS
  // =========================================================================
  console.log("\n[1] jonction dans node_modules, cible hors du worktree");
  mkWorktree(WT_JUNCTION);
  const LINK = mkLink(OUTSIDE, path.join(WT_JUNCTION, "node_modules", "linked-pkg"));
  check("fixture : node_modules/linked-pkg est un lien", fs.lstatSync(LINK).isSymbolicLink());
  check(
    "fixture : wt-junction est un vrai worktree du depot",
    git(["worktree", "list", "--porcelain"]).stdout.toLowerCase().indexOf(fwd(WT_JUNCTION).toLowerCase()) !== -1
  );

  let res = call("Bash", "git worktree remove " + q(WT_JUNCTION));
  refuses(res, "git worktree remove <worktree a jonction>", /1 lien\(s\)/);
  check(
    "  ... le premier lien est nomme",
    norm(res.stderr).indexOf(fwd(WT_JUNCTION) + "/node_modules/linked-pkg") !== -1,
    JSON.stringify(res.stderr)
  );
  check(
    "  ... reecriture : delier, verifier, PUIS git worktree remove",
    /delier[\s\S]*verifier qu.il n.en reste aucune[\s\S]*puis `git worktree remove`/.test(res.stderr) &&
      /Remove-ReparsePointsUnder/.test(res.stderr) &&
      /ReparsePoint/.test(res.stderr),
    JSON.stringify(res.stderr)
  );
  check(
    "  ... le lien situe DANS la cible n'est ni traverse ni nomme",
    norm(res.stderr).indexOf("inner-link") === -1,
    JSON.stringify(res.stderr)
  );
  check(
    "  ... la cible hors worktree est intacte",
    fs.readFileSync(VICTIM, "utf8").startsWith("hors du worktree")
  );

  // `--force` n'annule pas le refus : il ne protege pas la cible liee.
  refuses(call("Bash", "git worktree remove --force " + q(WT_JUNCTION)), "avec --force", LINKED_PKG);
  refuses(call("Bash", "git worktree remove -f " + q(WT_JUNCTION)), "avec -f", LINKED_PKG);
  refuses(call("Bash", "git worktree remove " + q(WT_JUNCTION) + " && echo done"), "suivi de && echo", LINKED_PKG);
  refuses(call("Bash", "git worktree remove " + q(WT_JUNCTION) + " 2>&1"), "avec redirection 2>&1", LINKED_PKG);
  refuses(call("Bash", "git worktree remove " + q(WT_JUNCTION) + " > out.txt 2>&1"), "avec redirection > out.txt", LINKED_PKG);
  refuses(call("Bash", "git worktree remove -- " + q(WT_JUNCTION)), "apres le separateur --", LINKED_PKG);
  refuses(
    call("Bash", "git -c core.autocrlf=false worktree remove " + q(WT_JUNCTION)),
    "option globale -c k=v avant worktree",
    LINKED_PKG
  );
  refuses(
    call("Bash", "git worktree remove " + q(WT_CLEAN_REAL) + " ; git worktree remove " + q(WT_JUNCTION)),
    "second retrait d'une commande composee",
    LINKED_PKG
  );
  refuses(call("Bash", "git worktree list\ngit worktree remove " + q(WT_JUNCTION)), "separe par un saut de ligne", LINKED_PKG);
  refuses(call("Bash", "FOO=1 git worktree remove " + q(WT_JUNCTION)), "prefixe VAR=valeur", LINKED_PKG);
  refuses(call("Bash", "env FOO=1 git worktree remove " + q(WT_JUNCTION)), "enveloppe env VAR=valeur", LINKED_PKG);
  refuses(call("Bash", "sudo git worktree remove " + q(WT_JUNCTION)), "enveloppe sudo", LINKED_PKG);
  refuses(call("Bash", "time git worktree remove " + q(WT_JUNCTION)), "prefixe time", LINKED_PKG);

  // Formes de resolution de la cible : toutes retombent sur le meme lien.
  refuses(call("Bash", "git worktree remove wt-junction", { cwd: ROOT }), "chemin relatif, resolu par le cwd du payload", LINKED_PKG);
  refuses(call("Bash", "git worktree remove ./wt-junction", { cwd: ROOT }), "./chemin relatif", LINKED_PKG);
  refuses(call("Bash", "git worktree remove wt-clean-real/../wt-junction", { cwd: ROOT }), "chemin relatif avec ..", LINKED_PKG);
  refuses(call("Bash", "git -C " + q(ROOT) + " worktree remove wt-junction"), "git -C <rep> + chemin relatif", LINKED_PKG);
  refuses(call("Bash", "git -C " + q(ROOT) + " worktree remove ./wt-junction"), "git -C <rep> + ./chemin", LINKED_PKG);
  refuses(call("Bash", "git worktree remove " + q(WT_JUNCTION) + "/"), "cible a barre finale", LINKED_PKG);

  // La commande veritable dans une chaine inline d'interpreteur.
  refuses(call("Bash", "bash -c 'git worktree remove " + q(WT_JUNCTION) + "'"), "bash -c '...'", LINKED_PKG);
  refuses(call("Bash", "bash -lc 'git worktree remove " + q(WT_JUNCTION) + "'"), "bash -lc '...'", LINKED_PKG);
  refuses(
    call("Bash", 'pwsh -CommandWithArgs "git worktree remove ' + q(WT_JUNCTION) + '"'),
    "pwsh -CommandWithArgs",
    LINKED_PKG
  );
  refuses(
    call("Bash", 'powershell -Command "git worktree remove \'' + fwd(WT_JUNCTION) + '\'"'),
    'powershell -Command "..."',
    LINKED_PKG
  );
  refuses(call("Bash", "cmd /c \"git worktree remove " + fwd(WT_JUNCTION) + "\""), 'cmd /c "..."', LINKED_PKG);
  refuses(call("PowerShell", "pwsh -c \"git worktree remove '" + fwd(WT_JUNCTION) + "'\""), 'pwsh -c "..." (outil PowerShell)', LINKED_PKG);

  if (IS_WIN) {
    const m = /^([A-Za-z]):(.*)$/.exec(WT_JUNCTION);
    const msys = "/" + m[1].toLowerCase() + m[2].split(path.sep).join("/");
    refuses(call("Bash", "git worktree remove " + q(msys)), "forme git-bash /d/... sous Windows", LINKED_PKG);
    refuses(call("PowerShell", "git worktree remove " + WT_JUNCTION), "chemin Windows a antislashs, sans guillemets (PowerShell)", LINKED_PKG);
    refuses(
      call("PowerShell", "git worktree remove '" + WT_JUNCTION + "'"),
      "chemin Windows entre guillemets simples (PowerShell)",
      LINKED_PKG
    );
  }

  // Un payload sans cwd retombe sur le repertoire du processus.
  refuses(
    callRaw(
      JSON.stringify({ tool_name: "Bash", tool_input: { command: "git worktree remove " + q(WT_JUNCTION) } }),
      undefined,
      REPO
    ),
    "payload sans champ cwd",
    LINKED_PKG
  );

  // Chemin a espace.
  mkWorktree(WT_SPACED);
  mkLink(OUTSIDE, path.join(WT_SPACED, "node_modules", "linked-pkg"));
  refuses(
    call("Bash", "git worktree remove " + q(WT_SPACED)),
    "chemin a espace, entre guillemets",
    /wt junction\/node_modules\/linked-pkg/
  );

  // =========================================================================
  // 2. Worktree propre  ->  PASSE, avec --force ou sans
  // =========================================================================
  console.log("\n[2] worktree propre");
  mkWorktree(WT_CLEAN);
  mkWorktree(WT_CLEAN_REAL);
  passes(call("Bash", "git worktree remove " + q(WT_CLEAN)), "sans --force");
  passes(call("Bash", "git worktree remove --force " + q(WT_CLEAN)), "avec --force");
  passes(call("Bash", "git worktree remove -f " + q(WT_CLEAN)), "avec -f");
  passes(call("Bash", "git worktree remove wt-clean", { cwd: ROOT }), "chemin relatif");
  passes(call("Bash", "git -C " + q(ROOT) + " worktree remove wt-clean"), "git -C <rep>");
  passes(call("Bash", "git worktree remove " + q(WT_CLEAN) + " 2>&1"), "avec redirection 2>&1");
  passes(call("PowerShell", "git worktree remove " + q(WT_CLEAN)), "outil PowerShell");
  passes(call("PowerShell", "git worktree remove " + WT_CLEAN), "outil PowerShell, chemin a antislashs");

  // Contre-epreuve : le PASS de la garde colle a git. Sur ce worktree propre,
  // le VRAI `git worktree remove` reussit — la garde n'a rien retenu.
  const real = git(["worktree", "remove", WT_CLEAN_REAL]);
  check(
    "le VRAI git worktree remove reussit sur le worktree propre",
    real.status === 0 && !fs.existsSync(WT_CLEAN_REAL),
    real.stderr
  );

  // =========================================================================
  // 3. Lien cree par npm  ->  REFUS
  // =========================================================================
  console.log("\n[3] lien cree par npm");
  mkWorktree(WT_NPM);
  fs.writeFileSync(
    path.join(WT_NPM, "package.json"),
    JSON.stringify({ name: "fixture-root", private: true, workspaces: ["packages/*"] }, null, 2)
  );
  fs.mkdirSync(path.join(WT_NPM, "packages", "leaf"), { recursive: true });
  fs.writeFileSync(
    path.join(WT_NPM, "packages", "leaf", "package.json"),
    JSON.stringify({ name: "leaf", version: "1.0.0" })
  );
  // `npm install` d'un depot sans dependance externe : aucun reseau. La
  // configuration passe par l'environnement (npm_config_*), pas par des
  // arguments a echapper.
  const npmEnv = {
    ...BASE_ENV,
    npm_config_cache: path.join(ROOT, ".npm-cache"),
    npm_config_audit: "false",
    npm_config_fund: "false",
    npm_config_update_notifier: "false",
    npm_config_offline: "true",
  };
  const npmCli = [
    path.join(path.dirname(process.execPath), "node_modules", "npm", "bin", "npm-cli.js"),
    path.join(path.dirname(process.execPath), "..", "lib", "node_modules", "npm", "bin", "npm-cli.js"),
  ].find((p) => fs.existsSync(p));
  const t0 = Date.now();
  const npmRun = npmCli
    ? spawnSync(process.execPath, [npmCli, "install", "--no-audit", "--no-fund"], { cwd: WT_NPM, env: npmEnv, encoding: "utf8" })
    : // npm.cmd ne se lance pas sans shell sous Windows : la commande est une CHAINE.
      spawnSync('"npm" install --no-audit --no-fund', { cwd: WT_NPM, env: npmEnv, encoding: "utf8", shell: true });
  const NPM_LINK = path.join(WT_NPM, "node_modules", "leaf");
  const npmLinkMade = npmRun.status === 0 && fs.existsSync(NPM_LINK) && fs.lstatSync(NPM_LINK).isSymbolicLink();
  // Pas de SKIP en silence : npm est sur chaque poste et chaque runner. Si la
  // fixture ne se monte pas, la suite le dit — un cas saute n'est pas un cas vert.
  check(
    "fixture : npm install cree le lien de workspace node_modules/leaf",
    npmLinkMade,
    ("exit=" + npmRun.status + " " + (npmRun.stderr || npmRun.stdout || String(npmRun.error))).slice(0, 400)
  );
  if (npmLinkMade) {
    createdLinks.push(NPM_LINK);
    console.log("  ... npm install : lien de workspace cree en " + (Date.now() - t0) + " ms");
    refuses(
      call("Bash", "git worktree remove " + q(WT_NPM)),
      "lien de workspace cree par npm install",
      /wt-npm\/node_modules\/leaf/
    );
  }

  // =========================================================================
  // 4. Les deux coques  ->  REFUS des deux, des deux outils seulement
  // =========================================================================
  console.log("\n[4] les deux coques");
  refuses(call("PowerShell", "git worktree remove " + q(WT_JUNCTION)), "outil PowerShell", LINKED_PKG);
  refuses(call("Bash", "git worktree remove " + q(WT_JUNCTION)), "outil Bash", LINKED_PKG);
  for (const tool of ["Read", "Edit", "Write", "Grep", "Agent"]) {
    passes(call(tool, "git worktree remove " + q(WT_JUNCTION), { file_path: "x.txt" }), "outil " + tool + " : hors sujet");
    passes(call(tool, "git worktree remove $WT", { file_path: "x.txt" }), "outil " + tool + " : jamais d'avertissement");
  }

  // =========================================================================
  // 5. Cible illisible  ->  PASSE avec AVERTISSEMENT, jamais un refus
  // =========================================================================
  console.log("\n[5] cible illisible depuis la commande");
  const NOT_READABLE = [
    ['variable bash "$WT"', 'git worktree remove "$WT"'],
    ["variable bash $WT", "git worktree remove $WT"],
    ['substitution $(dirname "$WT")', 'git worktree remove "$(dirname "$WT")"/wt'],
    ["variable bash ${WT}", "git worktree remove ${WT}"],
    ["joker *", "git worktree remove wt-*"],
    ["joker []", "git worktree remove wt-[aj]*"],
    ["tilde", "git worktree remove ~/wt-x"],
    ["variable PowerShell $env:WT", "git worktree remove $env:WT"],
    ["sous-expression PowerShell (Join-Path ...)", "git worktree remove (Join-Path $PWD wt-junction)"],
    ["echappement PowerShell (backtick)", "git worktree remove `$wt"],
    ["%TEMP% (cmd)", "git worktree remove %TEMP%\\wt-x"],
    ['git -C non lisible, cible lisible', 'git -C "$REPO" worktree remove wt-junction'],
    ['second segment non lisible', 'echo start; git worktree remove "$WT"'],
    ['dans bash -c "..."', 'bash -c "git worktree remove \\"$WT\\""'],
  ];
  for (const [name, command] of NOT_READABLE) {
    warns(call("Bash", command), name, RECOUNT);
  }
  warns(call("PowerShell", "git worktree remove $env:WT"), "outil PowerShell : $env:WT", RECOUNT);
  warns(
    call("Bash", "git worktree remove " + q(WT_CLEAN) + ' && git worktree remove "$WT"'),
    "cible lisible propre puis cible illisible",
    RECOUNT
  );
  // L'avertissement dit pourquoi et comment verifier.
  res = call("Bash", 'git worktree remove "$WT"');
  check(
    "  ... il nomme la cible telle qu'ecrite",
    warnContext(res).additionalContext.indexOf("`$WT`") !== -1,
    res.stdout
  );
  check(
    "  ... il dit le danger (suit un lien, supprime la cible)",
    /SUIT un lien et supprime l.arbre CIBLE/.test(warnContext(res).additionalContext),
    res.stdout
  );
  // Un retrait mesurable dans la meme commande : le REFUS prime.
  refuses(
    call("Bash", 'git worktree remove "$WT" && git worktree remove ' + q(WT_JUNCTION)),
    "cible illisible puis cible a jonction : le refus prime",
    LINKED_PKG
  );
  // Une erreur interne sur une cible IDENTIFIEE (ici : un cwd de payload qui
  // n'est pas un chemin, donc une cible relative irresolvable) ne donne ni un
  // blocage ni un passage muet : la garde dit qu'elle n'a pas evalue.
  warns(
    callRaw(JSON.stringify({ tool_name: "Bash", cwd: 42, tool_input: { command: "git worktree remove wt-junction" } })),
    "garde en erreur sur une cible identifiee (cwd de payload non textuel)",
    /n.a pas pu evaluer/
  );
  check(
    "  ... le refus, lui, reste entier sur la meme commande",
    callRaw(JSON.stringify({ tool_name: "Bash", cwd: 42, tool_input: { command: "git worktree remove " + q(WT_JUNCTION) } })).code === 2
  );

  // Revue du 30/12 (myia-ai-01) : une COMMANDE CONSTRUITE par une substitution
  // (`$(...)` ou des accents graves) n'est pas lue du tout -- ni refus, ni
  // avertissement. Ce n'est PAS le cas 5 : la cible y serait litterale, c'est
  // la commande entiere qui est produite par la substitution, et la garde ne
  // voit meme pas le `git`. La limite est ecrite dans le document de la garde
  // (docs/harness/reference/worktree-remove-guard.md).
  for (const [name, command] of [
    ["commande construite par $(...)", "$(git worktree remove " + q(WT_JUNCTION) + ")"],
    ["commande construite par accents graves", "`git worktree remove " + q(WT_JUNCTION) + "`"],
  ]) {
    passes(call("Bash", command), name);
  }

  // =========================================================================
  // 6. Recherche bornee : pas aboutie -> REFUS PAR PRUDENCE
  // =========================================================================
  console.log("\n[6] recherche bornee en temps");
  res = call("Bash", "git worktree remove " + q(WT_CLEAN), { env: { WORKTREE_REMOVE_GUARD_BUDGET_MS: "0" } });
  refuses(res, "budget 0 ms : la recherche n'a pas le temps d'aboutir", /REFUS PAR PRUDENCE/);
  check(
    "  ... il dit pourquoi (absence de lien non prouvee)",
    /n.a pas abouti dans le temps imparti \(0 ms\)/.test(res.stderr) && /n.est donc PAS prouvee/.test(res.stderr),
    JSON.stringify(res.stderr)
  );
  check(
    "  ... le message porte la commande qui verifie a la main (PowerShell)",
    norm(res.stderr).indexOf("Get-ChildItem -LiteralPath '" + fwd(WT_CLEAN) + "' -Recurse -Force -Attributes ReparsePoint") !== -1,
    JSON.stringify(res.stderr)
  );
  check(
    "  ... et sa forme git bash (find -type l)",
    norm(res.stderr).indexOf("find '" + fwd(WT_CLEAN) + "' -type l") !== -1,
    JSON.stringify(res.stderr)
  );

  // Jonction vers un ancetre : si la garde suivait les liens, la recherche
  // bouclerait jusqu'au budget par defaut (10 s).
  mkWorktree(WT_LOOP);
  mkLink(WT_LOOP, path.join(WT_LOOP, "node_modules", "loop"));
  res = call("Bash", "git worktree remove " + q(WT_LOOP));
  refuses(res, "jonction vers un ancetre (cycle)", /1 lien\(s\)/);
  check(
    "  ... un seul lien nomme : le cycle n'est pas suivi",
    norm(res.stderr).indexOf(fwd(WT_LOOP) + "/node_modules/loop") !== -1,
    JSON.stringify(res.stderr)
  );
  check("  ... en moins de temps que le budget (5 s)", res.ms < 5000, res.ms + " ms");
  check("  ... le worktree du cycle est intact", fs.existsSync(path.join(WT_LOOP, "a.txt")));

  // Budget illisible, vide ou negatif -> defaut : un budget invalide ne doit
  // ni retirer la borne (NaN ne borne rien) ni bloquer.
  for (const bad of ["abc", "-5", ""]) {
    passes(
      call("Bash", "git worktree remove " + q(WT_CLEAN), { env: { WORKTREE_REMOVE_GUARD_BUDGET_MS: bad } }),
      "budget invalide '" + bad + "' -> defaut, worktree propre"
    );
    refuses(
      call("Bash", "git worktree remove " + q(WT_JUNCTION), { env: { WORKTREE_REMOVE_GUARD_BUDGET_MS: bad } }),
      "budget invalide '" + bad + "' -> defaut, jonction",
      LINKED_PKG
    );
  }

  // =========================================================================
  // 7. Formes benignes proches  ->  PASSE, sans rien dire
  // =========================================================================
  console.log("\n[7] formes benignes proches");
  const PASS = [
    ["git worktree list", "git worktree list"],
    ["git worktree add", "git worktree add ../wt-x -b b"],
    ["git worktree prune", "git worktree prune"],
    ["git worktree move", "git worktree move " + q(WT_CLEAN) + " ../elsewhere"],
    ["git worktree repair", "git worktree repair"],
    ["git worktree remove sans cible", "git worktree remove"],
    ["git worktree remove --force sans cible", "git worktree remove --force"],
    ["git worktree remove -f sans cible", "git worktree remove -f"],
    ["git worktree remove > log sans cible", "git worktree remove > log.txt"],
    ["git worktree remove -- sans cible", "git worktree remove --"],
    ["la phrase dans une string", 'echo "git worktree remove ../wt-junction"'],
    ["la phrase dans un commentaire", "# git worktree remove ../wt-junction"],
    ["commande non git portant les mots", "node scripts/git/worktree-remove-all.js --force"],
    ["cible absente", "git worktree remove " + q(path.join(ROOT, "absent"))],
    ["cible qui n'est pas un repertoire", "git worktree remove " + q(path.join(REPO, "a.txt"))],
    ["rm -rf : hors sujet pour cette garde", "rm -rf ../wt-junction"],
    ["git branch -D", "git branch -D wt/x"],
    ["git status", "git status"],
    ["commande vide", ""],
  ];
  for (const [name, command] of PASS) {
    passes(call("Bash", command), name);
  }

  // =========================================================================
  // 8. La cible elle-meme est un lien  ->  REFUS
  // =========================================================================
  console.log("\n[8] cible elle-meme lien");
  mkLink(WT_CLEAN, WT_ALIAS);
  res = call("Bash", "git worktree remove " + q(WT_ALIAS));
  refuses(res, "git worktree remove <lien vers un worktree>", /1 lien\(s\)/);
  check(
    "  ... le lien nomme est la cible elle-meme",
    norm(res.stderr).indexOf("\n  1. " + fwd(WT_ALIAS) + "\n") !== -1,
    JSON.stringify(res.stderr)
  );

  // =========================================================================
  // 9. Lien symbolique de fichier (la ou l'OS permet d'en creer)
  // =========================================================================
  console.log("\n[9] lien symbolique de fichier");
  mkWorktree(WT_SYM);
  let symError = null;
  const FILE_LINK = path.join(WT_SYM, "node_modules", ".bin", "tool");
  try {
    fs.mkdirSync(path.dirname(FILE_LINK), { recursive: true });
    fs.symlinkSync(path.join("..", "..", "a.txt"), FILE_LINK, "file");
    createdLinks.push(FILE_LINK);
  } catch (e) {
    symError = e.code || String(e);
  }
  if (symError === null) {
    refuses(
      call("Bash", "git worktree remove " + q(WT_SYM)),
      "lien symbolique de fichier sous la cible",
      /wt-sym\/node_modules\/\.bin\/tool/
    );
  } else {
    // Windows sans privilege de lien symbolique : le cas est couvert par les
    // jonctions (meme rapport de `lstat`), et le saut est compte, pas muet.
    skip("lien symbolique de fichier sous la cible", "symlink " + symError + " : privilege absent sur ce poste");
  }

  // =========================================================================
  // 10. Plusieurs liens : les premiers sont nommes, le reste compte
  // =========================================================================
  console.log("\n[10] plusieurs liens");
  mkWorktree(WT_MANY);
  for (let i = 0; i < 8; i += 1) mkLink(OUTSIDE, path.join(WT_MANY, "node_modules", "pkg-" + i));
  res = call("Bash", "git worktree remove " + q(WT_MANY));
  refuses(res, "huit jonctions", /8 lien\(s\)/);
  check(
    "  ... 5 nommes, 3 comptes",
    (norm(res.stderr).match(/\n {2}\d\. [^\n]*node_modules\/pkg-\d/g) || []).length === 5 &&
      /et 3 autre\(s\)/.test(res.stderr),
    JSON.stringify(res.stderr)
  );
  check(
    "  ... les 5 nommes sont des liens du worktree",
    [0, 1, 2, 3, 4].every((i) => norm(res.stderr).indexOf("wt-many/node_modules/pkg-" + i) !== -1),
    JSON.stringify(res.stderr)
  );
  check(
    "  ... le lien dans la cible n'est pas nomme",
    norm(res.stderr).indexOf("inner-link") === -1,
    JSON.stringify(res.stderr)
  );

  // =========================================================================
  // 11. Rollback et FAIL-OPEN
  // =========================================================================
  console.log("\n[11] rollback et fail-open");
  const OFF = { WORKTREE_REMOVE_GUARD: "0" };
  passes(call("Bash", "git worktree remove " + q(WT_JUNCTION), { env: OFF }), "WORKTREE_REMOVE_GUARD=0 desactive le refus");
  passes(call("Bash", 'git worktree remove "$WT"', { env: OFF }), "WORKTREE_REMOVE_GUARD=0 desactive aussi l'avertissement");
  passes(callRaw("{not json"), "JSON malforme = exit 0 (fail-open)");
  passes(callRaw(""), "entree vide = exit 0");
  passes(callRaw("null"), "payload null = exit 0");
  passes(callRaw(JSON.stringify({ tool_name: "Bash" })), "tool_input absent = exit 0");
  passes(callRaw(JSON.stringify({ tool_name: "Bash", tool_input: {} })), "command absente = exit 0");
  passes(callRaw(JSON.stringify({ tool_name: "Bash", tool_input: { command: 42 } })), "command non textuelle = exit 0");
  passes(callRaw(JSON.stringify({ tool_name: "Bash", tool_input: { command: [] } })), "command d'un type inattendu = exit 0");
  passes(callRaw("{not json", OFF), "garde desactivee et JSON malforme = exit 0");

  // =========================================================================
  // 12. La garde n'a rien touche
  // =========================================================================
  console.log("\n[12] aucun effet de bord");
  check("le worktree a jonction est toujours la", fs.existsSync(path.join(WT_JUNCTION, "a.txt")));
  check("sa jonction aussi", fs.lstatSync(LINK).isSymbolicLink());
  check("la cible hors worktree a survecu a toute la suite", fs.readFileSync(VICTIM, "utf8").startsWith("hors du worktree"));
  check("le lien dans la cible a survecu", fs.lstatSync(path.join(OUTSIDE, "inner-link")).isSymbolicLink());
} catch (e) {
  failures += 1;
  console.log("  FAIL suite interrompue : " + (e && e.stack ? e.stack.split("\n").slice(0, 3).join(" | ") : e));
}

// --- Menage : les liens d'abord (jamais suivis), puis l'arbre jetable ------

for (const link of createdLinks.concat(path.join(OUTSIDE, "inner-link"))) {
  try {
    fs.unlinkSync(link);
  } catch (e) {
    // deja retire ou illisible : rmSync ne suit pas un lien, on continue.
  }
}

// Les objets git sont en lecture seule sous Windows : on rend l'arbre
// supprimable avant de le retirer.
function unprotect(dir) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch (e) {
    return;
  }
  for (const ent of entries) {
    const full = path.join(dir, ent.name);
    if (ent.isSymbolicLink()) continue;
    if (ent.isDirectory()) unprotect(full);
    else {
      try {
        fs.chmodSync(full, 0o666);
      } catch (e) {
        // rien a faire
      }
    }
  }
}

try {
  unprotect(ROOT);
  fs.rmSync(ROOT, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 });
} catch (e) {
  // dit plus bas, sans masquer le bilan.
}
if (fs.existsSync(ROOT)) {
  console.log("  WARN depot jetable non retire : " + ROOT);
}

const tally = (skips > 0 ? ", " + skips + " skipped" : "") + ")";
console.log(
  failures === 0
    ? "\nGUARD-WORKTREE-REMOVE: ALL GREEN (" + assertions + " assertions" + tally
    : "\nGUARD-WORKTREE-REMOVE: " + failures + " FAILURE(S) / " + assertions + " assertions" + tally
);
process.exit(failures === 0 ? 0 : 1);
