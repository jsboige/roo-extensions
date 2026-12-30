#!/usr/bin/env python3
"""
test_dryrun_switch_binding.py — #5976: a script that declares -DryRun must REFUSE
an unknown switch.

Before the fix, 39 tracked scripts declared `[switch]$DryRun` with neither
`[CmdletBinding()]` nor `[Parameter()]`: PowerShell then accepts any unknown switch
without a word. Measured on myia-ai-01, 30/12 00:30Z: `Deploy-GlobalConfig.ps1
-WhatIf` printed "Files deployed: 29", exited 0, and wrote into
~/.claude/settings.json — the safe reflex triggered the gesture.

The census behind that number (measured on this branch): 71 tracked scripts
declare a script-level `-DryRun`; 39 of them accepted any unknown switch. 32 got
`[CmdletBinding()]`; 7 declare their own `Verbose` parameter, which the binder
refuses when it is declared twice (MetadataError, exit 1, PS 5.1 and 7) — they
refuse unknown arguments with an explicit `$args` guard instead.

Three layers, each independent of the others:

  1. STATIC  — every tracked script whose SCRIPT-LEVEL parameter block declares
     `[switch]$DryRun` is either an advanced script (its parameter block is bound by
     `[CmdletBinding()]`, or already declares a `[Parameter()]` attribute) or a NAMED
     exception, and no exception is stale. The 7 exceptions of the "args-guard" kind
     declare their own `Verbose` parameter: under `[CmdletBinding()]` the binder
     refuses the script itself (MetadataError, exit 1, PowerShell 5.1 and 7), so they
     refuse unknown arguments with an explicit `$args` guard instead — the guard is
     checked here and exercised by layer 2. The "quoted" exceptions are scripts whose
     `-DryRun` sits in a function's parameter block or in a fixture: they take no
     switch from a command line, and the layer checks that the exception is not stale.

     1b. STATIC too, the trap the repair opens: under Windows PowerShell 5.1 an
     advanced script binds its parameters BEFORE its own scope exists, so a
     parameter default that reads $PSScriptRoot sees an empty variable. Measured
     30/12: three tests of purge-msal.Tests.ps1 went red on marshall-scripts-pester
     (the script runs under powershell.exe 5.1) and were green on every PS 7 job.
     No advanced script may read a script-scope variable in a default; the default
     is resolved in the body (TestAdvancedScriptParamDefaults).

  2. RUNTIME — for each of those scripts, its REAL parameter block (plus its guard,
     when it has one) is copied to a throwaway file and run: `-WhatIf` and a misspelt
     `-DryRun` must not reach the body, `-DryRun` must. The copy is what makes the
     test safe: the body of the probe is a single `Write-Output`, never the real
     script, so a regression cannot write anything.

  3. DEPLOY — the issue's own reproduction, hermetic: `Deploy-GlobalConfig.ps1` is
     run with USERPROFILE pointed at an empty directory. `-WhatIf` must exit non-zero
     and deploy nothing; the control (a real deploy into the sandbox) proves the
     instrument can see a deployment when one happens. Windows-only: the script
     builds its paths with backslashes, so on Linux a full run would be an EMPTY
     success (all SKIP, exit 0) — worse than a failure, it would test nothing.

Runs on PowerShell 7 or Windows PowerShell 5.1 (first one found on PATH); the
runtime layer is skipped when neither is installed.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

DRYRUN_PARAM = re.compile(r"\[switch\]\s*\$DryRun\b", re.I)
CMDLETBINDING = re.compile(r"\[CmdletBinding\b", re.I)
SUPPORTS_SHOULD_PROCESS = re.compile(r"\[CmdletBinding\s*\([^)]*SupportsShouldProcess", re.I)
PARAM_ATTRIBUTE = re.compile(r"\[Parameter\b", re.I)

# A parameter named like a common parameter cannot be declared under
# [CmdletBinding()]: the binder refuses the whole script (MetadataError, exit 1).
COMMON_PARAMETERS = frozenset({
    "Verbose", "Debug", "ErrorAction", "WarningAction", "InformationAction",
    "ErrorVariable", "WarningVariable", "InformationVariable", "OutVariable",
    "OutBuffer", "PipelineVariable", "WhatIf", "Confirm",
})

# kind "args-guard": the script declares its own Verbose parameter. [CmdletBinding()]
# would make the script unrunnable, so the unknown arguments are refused by an
# explicit `$args` guard instead (checked by the static layer, exercised by the
# runtime layer).
# kind "quoted": the `[switch]$DryRun` of the issue's filter is NOT a parameter of
# this script — it sits in a function's parameter block or in a fixture written by a
# test. Such a script takes no switch from a command line.
EXCEPTIONS = {
    "scripts/docs/analyze-docs-organization-sddd.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/docs/organize-docs-root-simple.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/maintenance/cleanup-untitled-tasks.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/review/auto-review.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/review/start-auto-review.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/roosync/roosync_granular_diff.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/windows/docker-wsl-watchdog.ps1": (
        "args-guard", "declares its own -Verbose parameter"),
    "scripts/dashboard-scheduler/boot-cycle.ps1": (
        "quoted", "-DryRun belongs to the function Initialize-BootCycle (dot-sourced library)"),
    "scripts/encoding/fix-emoji-encoding-issues.ps1": (
        "quoted", "-DryRun belongs to the function Repair-EmojiEncoding (the script has no parameter block)"),
    "scripts/testing/unit/backup-claude-transcripts.Tests.ps1": (
        "quoted", "the text sits in a fixture the test writes to a temporary directory"),
    "scripts/testing/unit/docker-wsl-watchdog.Tests.ps1": (
        "quoted", "the text sits in the here-string harness the test writes to a temporary directory"),
    "scripts/testing/unit/new-workspace-from-template.Tests.ps1": (
        "quoted", "-DryRun belongs to the test's own function Invoke-Bootstrap"),
}


def _powershell():
    for exe in ("pwsh", "powershell"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def _tracked_scripts():
    """Every tracked .ps1 outside the archives (the issue's own scope)."""
    completed = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", "*.ps1"],
        capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise unittest.SkipTest("git ls-files failed: %s" % completed.stderr.strip()[:200])
    files = [f for f in completed.stdout.split("\0") if f and "archive" not in f.lower()]
    if not files:
        raise unittest.SkipTest("git ls-files returned no .ps1")
    return files


def _read(path):
    return path.read_bytes().decode("utf-8-sig", errors="replace")


def _first_statement(lines):
    """(index, text) of the first statement that is not a comment, a `using` or blank."""
    in_block = False
    for index, raw in enumerate(lines):
        stripped = raw.strip()
        if in_block:
            if "#>" in stripped:
                in_block = False
            continue
        if stripped.startswith("<#"):
            if "#>" not in stripped:
                in_block = True
            continue
        if not stripped or stripped.startswith("#") or stripped.lower().startswith("using "):
            continue
        return index, stripped
    return -1, ""


def _param_block(lines):
    """(attr, start, end) line indexes of the script-level parameter block, or None.

    `attr` is the index of the attribute line that precedes the block (e.g.
    `[CmdletBinding()]`), or -1 when there is none; `start` is the `param(` line
    and `end` the line closing the parameter list.
    """
    index, statement = _first_statement(lines)
    if index < 0:
        return None
    attr = -1
    start = index
    if not statement.lower().startswith("param("):
        # an attribute line: the parameter block follows it
        if not statement.startswith("["):
            return None
        attr = index
        for cursor in range(index + 1, min(index + 12, len(lines))):
            if lines[cursor].strip().lower().startswith("param("):
                start = cursor
                break
        else:
            return None
    end = start
    if re.match(r"^param\s*\(.*\)\s*$", lines[start].strip(), re.S):
        # a one-line parameter block: `param()` or `param([switch]$DryRun)`.
        # Without this the scan for the closing line walks into the body and
        # reads the parameters of the functions it meets there.
        end = start
    else:
        while end < len(lines) and not re.match(r"^\)\s*(;.*)?$", lines[end].strip()):
            end += 1
    if end >= len(lines):
        return None
    return attr, start, end


def _declared_names(lines, start, end):
    body = "\n".join(re.sub(r"#.*", "", line) for line in lines[start:end + 1])
    return {name.lower() for name in re.findall(r"\$(\w+)", body)}


def _guard_lines(lines, end):
    """The `$args` guard that follows the parameter block, or None.

    The guard is introduced by its own comment lines, so comments and blanks are
    skipped before looking for it.
    """
    cursor = end + 1
    while cursor < len(lines):
        stripped = lines[cursor].strip()
        if not stripped or stripped.startswith("#"):
            cursor += 1
            continue
        break
    if cursor >= len(lines) or not lines[cursor].strip().startswith("if ($args.Count"):
        return None
    guard = []
    while cursor < len(lines):
        guard.append(lines[cursor])
        if lines[cursor].strip() == "}":
            return guard
        cursor += 1
    return None


SCRIPT_SCOPE_IN_DEFAULT = re.compile(r"\$(PSScriptRoot|PSCommandPath|MyInvocation)\b", re.I)


def _script_scope_defaults(lines, start, end):
    """[(parameter name, line number)] whose DEFAULT reads a script-scope variable.

    Under Windows PowerShell 5.1 an advanced script binds its parameters BEFORE
    the script scope exists: $PSScriptRoot is empty and $MyInvocation.MyCommand.Path
    is null while the defaults are evaluated (measured 30/12 -- see
    TestAdvancedScriptParamDefaults). The block is split into parameters on the
    commas that sit outside every bracket and every string; in each parameter the
    default is what follows the `=` of the variable it declares.
    """
    code = []
    for raw in lines[start:end + 1]:
        quote = None
        kept = []
        for char in raw:
            if quote:
                kept.append(char)
                if char == quote:
                    quote = None
                continue
            if char in "'\"":
                quote = char
            elif char == "#":
                break
            kept.append(char)
        code.append("".join(kept))
    text = re.sub(r"(?s)<#.*?#>", "", "\n".join(code))
    body_start = text.index("(") + 1
    body_end = text.rindex(")")
    chunks = []
    depth = 0
    quote = None
    begin = body_start
    index = body_start
    while index < body_end:
        char = text[index]
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            chunks.append((begin, text[begin:index]))
            begin = index + 1
        index += 1
    chunks.append((begin, text[begin:body_end]))
    found = []
    for offset, chunk in chunks:
        match = re.search(r"\$(\w+)\s*=", chunk)
        if not match:
            continue
        if not SCRIPT_SCOPE_IN_DEFAULT.search(chunk[match.end():]):
            continue
        line_number = start + text[:offset + match.start()].count("\n") + 1
        found.append((match.group(1), line_number))
    return found


def _scripts_with_script_level_dryrun():
    """Every tracked script whose SCRIPT-LEVEL parameter block declares -DryRun."""
    found = []
    for relative in _tracked_scripts():
        path = REPO_ROOT / relative
        if not path.is_file():
            continue
        text = _read(path)
        if not DRYRUN_PARAM.search(text):
            continue
        lines = text.splitlines()
        block = _param_block(lines)
        if block is None:
            continue
        attr, start, end = block
        names = _declared_names(lines, start, end)
        if "dryrun" not in names:
            continue
        attr_text = "\n".join(lines[attr:start]) if attr >= 0 else ""
        block_text = "\n".join(
            line for line in lines[start:end + 1] if not line.strip().startswith("#"))
        found.append({
            "path": relative,
            "lines": lines,
            "attr": attr,
            "start": start,
            "end": end,
            "names": names,
            # An advanced script binds its parameters: [CmdletBinding()] on the
            # attribute line, or a [Parameter()] attribute on one of them.
            "advanced": bool(CMDLETBINDING.search(attr_text)
                             or PARAM_ATTRIBUTE.search(block_text)),
            "supports_should_process": bool(SUPPORTS_SHOULD_PROCESS.search(attr_text)),
            "mandatory": bool(re.search(r"\[Parameter\([^)]*Mandatory\s*=\s*\$?true",
                                        block_text, re.I)),
            "guard": _guard_lines(lines, end),
            "end": end,
        })
    return found


class TestDryRunBindingStatic(unittest.TestCase):
    """Layer 1 — the declared contract of #5976."""

    def test_every_script_level_dryrun_is_bound_or_an_exception(self):
        problems = []
        for script in _scripts_with_script_level_dryrun():
            path = script["path"]
            if script["advanced"] or script["guard"]:
                continue
            kind, _reason = EXCEPTIONS.get(path, (None, None))
            if kind != "args-guard":
                problems.append(
                    "%s: declares [switch]$DryRun at script level without [CmdletBinding()] "
                    "and without an $args guard" % path)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_exception_list_has_no_stale_entry(self):
        problems = []
        for path, (kind, reason) in EXCEPTIONS.items():
            if kind not in ("args-guard", "quoted"):
                problems.append("%s: unknown exception kind %r" % (path, kind))
            if not reason.strip():
                problems.append("%s: exception without a reason" % path)
            if not (REPO_ROOT / path).is_file():
                problems.append("%s: exception points at a file that does not exist" % path)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_args_guard_exceptions_really_carry_their_guard(self):
        problems = []
        for path, (kind, _reason) in EXCEPTIONS.items():
            if kind != "args-guard":
                continue
            lines = _read(REPO_ROOT / path).splitlines()
            block = _param_block(lines)
            if block is None:
                problems.append("%s: no script-level parameter block" % path)
                continue
            if _guard_lines(lines, block[2]) is None:
                problems.append("%s: no $args guard after the parameter block" % path)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_stale_exception(self):
        """A "quoted" exception must not declare a script-level -DryRun any more."""
        declared = {s["path"] for s in _scripts_with_script_level_dryrun()}
        problems = []
        for path, (kind, _reason) in EXCEPTIONS.items():
            if kind == "quoted" and path in declared:
                problems.append("%s: exception says the -DryRun is quoted, "
                                "but the script declares it at script level" % path)
            if kind == "args-guard" and path not in declared:
                problems.append("%s: exception says the script declares -DryRun, "
                                "but it does not (the exception is stale)" % path)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_bound_script_declares_a_common_parameter_name(self):
        """[CmdletBinding()] + a parameter named like a common one = unrunnable script."""
        problems = []
        for script in _scripts_with_script_level_dryrun():
            if not script["advanced"]:
                continue
            attr_text = "\n".join(script["lines"][script["attr"]:script["start"]]) \
                if script["attr"] >= 0 else ""
            if not CMDLETBINDING.search(attr_text):
                continue
            clashes = sorted(script["names"] & COMMON_PARAMETERS)
            if clashes:
                problems.append("%s: declares %s under [CmdletBinding()]" % (
                    script["path"], ", ".join(clashes)))
        self.assertEqual(problems, [], "\n".join(problems))


class TestAdvancedScriptParamDefaults(unittest.TestCase):
    """Layer 1b — the trap that [CmdletBinding()] opens on Windows PowerShell 5.1.

    An advanced script binds its parameters BEFORE its own scope exists, so a
    parameter default that reads $PSScriptRoot is evaluated against an EMPTY
    variable: `Join-Path $PSScriptRoot x` dies at binding (exit 1) and an
    interpolated default turns silently into a relative path. PowerShell 7 binds
    later and never shows it. Measured 30/12 on marshall-scripts-pester:
    `[CmdletBinding()]` added to install-msal-purge-watch.ps1 by #5976 made three
    tests of purge-msal.Tests.ps1 fail (the script runs under powershell.exe 5.1),
    green on every PS 7 job.

    The default is resolved in the body instead (the idiom of
    scripts/testing/run-listener-pester-suites.ps1). Static: no shell needed.
    """

    def test_no_advanced_script_reads_a_script_scope_variable_in_a_default(self):
        problems = []
        advanced = 0
        for relative in _tracked_scripts():
            path = REPO_ROOT / relative
            if not path.is_file():
                continue
            lines = _read(path).splitlines()
            block = _param_block(lines)
            if block is None:
                continue
            attr, start, end = block
            attr_text = "\n".join(lines[attr:start]) if attr >= 0 else ""
            if not CMDLETBINDING.search(attr_text):
                continue
            advanced += 1
            for name, line_number in _script_scope_defaults(lines, start, end):
                problems.append(
                    "%s:%d: parameter $%s reads a script-scope variable in its default -- "
                    "resolve it in the body instead" % (relative, line_number, name))
        # An instrument that reads nothing proves nothing: the sweep must see the
        # advanced scripts of this repository.
        self.assertGreater(advanced, 0, "no advanced script found: the sweep read nothing")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_the_detector_sees_the_three_shapes_and_ignores_the_body(self):
        lines = """\
[CmdletBinding()]
param(
    # $PSScriptRoot in a comment is not a default: $Comment = $PSScriptRoot
    [Parameter(Mandatory = $false)]
    [string]$Clean = '',
    [string]$ByCommand = (Join-Path $PSScriptRoot 'x.ps1'),
    [string]$Interpolated = "$PSScriptRoot/../..",
    [string[]]$List = @('a', 'b'),
    [string]$Last = 'z'
)
if (-not $Clean) { $Clean = Join-Path $PSScriptRoot 'x.ps1' }
""".splitlines()
        attr, start, end = _param_block(lines)
        self.assertGreaterEqual(attr, 0)
        found = _script_scope_defaults(lines, start, end)
        self.assertEqual([name for name, _ in found], ["ByCommand", "Interpolated"])
        self.assertEqual([number for _, number in found], [6, 7])


class TestDryRunBindingRuntime(unittest.TestCase):
    """Layer 2 — the real parameter block of each script, run on a throwaway copy."""

    @classmethod
    def setUpClass(cls):
        cls.shell = _powershell()
        if not cls.shell:
            raise unittest.SkipTest("neither pwsh nor powershell is installed")
        cls.scripts = _scripts_with_script_level_dryrun()
        if not cls.scripts:
            raise unittest.SkipTest("no script declares a script-level -DryRun")
        # A mandatory parameter cannot be satisfied by the probe (its value is the
        # script's business, not the binder's): those scripts are covered by the
        # static layer only.
        cls.scripts = [s for s in cls.scripts if not s["mandatory"]]

    def _run_cases(self):
        """Run the three cases (whatif / misspelt / dryrun) on every script, once."""
        workdir = Path(tempfile.mkdtemp(prefix="dryrun-binding-"))
        try:
            cases = []
            for index, script in enumerate(self.scripts):
                start, end = script["start"], script["end"]
                probe = []
                if script["attr"] >= 0:
                    # the attribute ([CmdletBinding()]) is part of what makes the
                    # script advanced: without it, the probe would be a simple script
                    probe += script["lines"][script["attr"]:start]
                probe += script["lines"][start:end + 1]
                if script["guard"]:
                    probe += script["guard"]
                probe.append("Write-Output 'BODY-RAN'")
                text = "\n".join(probe) + "\n"
                probe_path = workdir / ("probe-%03d.ps1" % index)
                encoding = "utf-8-sig" if any(ord(c) > 127 for c in text) else "utf-8"
                probe_path.write_text(text, encoding=encoding, newline="\n")
                cases.append({
                    "id": script["path"],
                    "probe": str(probe_path),
                    "supports_should_process": script["supports_should_process"],
                })
            cases_path = workdir / "cases.json"
            cases_path.write_text(json.dumps(cases), encoding="utf-8")
            driver = workdir / "driver.ps1"
            driver.write_text(
                "param([string]$CasesPath)\n"
                "$cases = Get-Content -LiteralPath $CasesPath -Raw | ConvertFrom-Json\n"
                "foreach ($case in $cases) {\n"
                "  foreach ($variant in @('whatif', 'misspelt', 'dryrun')) {\n"
                "    $global:LASTEXITCODE = 0\n"
                "    $body = $false\n"
                "    $errorName = ''\n"
                "    try {\n"
                "      if ($variant -eq 'whatif') { $out = & $case.probe -WhatIf 2>&1 }\n"
                "      elseif ($variant -eq 'misspelt') { $out = & $case.probe -DryRunn 2>&1 }\n"
                "      else { $out = & $case.probe -DryRun 2>&1 }\n"
                "      foreach ($line in $out) { if (\"$line\" -eq 'BODY-RAN') { $body = $true } }\n"
                "    } catch {\n"
                "      $errorName = $_.Exception.GetType().Name\n"
                "      foreach ($line in $_.Exception.Message) { }\n"
                "    }\n"
                "    \"RES`t$($case.id)`t$variant`t$body`t$global:LASTEXITCODE`t$errorName\"\n"
                "  }\n"
                "}\n",
                encoding="utf-8", newline="\n")
            # Some parameter blocks take their default from $env:USERPROFILE: on a
            # Linux runner that variable is unset and the binding itself would fail.
            environment = dict(os.environ, USERPROFILE=str(workdir))
            completed = subprocess.run(
                [self.shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(driver), "-CasesPath", str(cases_path)],
                capture_output=True, text=True, errors="replace", env=environment, timeout=900)
            if completed.returncode != 0:
                self.fail("driver failed (exit %s): %s" % (
                    completed.returncode, (completed.stderr or completed.stdout)[-800:]))
            results = {}
            for line in completed.stdout.splitlines():
                if not line.startswith("RES\t"):
                    continue
                parts = line.split("\t")
                if len(parts) < 6:
                    continue
                results[(parts[1], parts[2])] = {
                    "body": parts[3] == "True",
                    "exit": parts[4],
                    "error": parts[5],
                }
            return results
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def test_unknown_switches_never_reach_the_body(self):
        results = self._run_cases()
        problems = []
        for script in self.scripts:
            path = script["path"]
            for variant in ("whatif", "misspelt"):
                outcome = results.get((path, variant))
                if outcome is None:
                    problems.append("%s: no result for %s" % (path, variant))
                    continue
                if variant == "whatif" and script["supports_should_process"]:
                    continue  # -WhatIf is a legitimate common parameter there
                refused = bool(outcome["error"]) or outcome["exit"] not in ("0", "")
                if outcome["body"] or not refused:
                    problems.append(
                        "%s: -%s reached the body (body=%s, exit=%s, error=%s)" % (
                            path, variant, outcome["body"], outcome["exit"], outcome["error"]))
        self.assertEqual(problems, [], "\n".join(problems))

    def test_dryrun_still_binds(self):
        results = self._run_cases()
        problems = []
        for script in self.scripts:
            outcome = results.get((script["path"], "dryrun"))
            if outcome is None:
                problems.append("%s: no result for -DryRun" % script["path"])
                continue
            if not outcome["body"] or outcome["error"] or outcome["exit"] not in ("0", ""):
                problems.append(
                    "%s: -DryRun did not reach the body (body=%s, exit=%s, error=%s)" % (
                        script["path"], outcome["body"], outcome["exit"], outcome["error"]))
        self.assertEqual(problems, [], "\n".join(problems))


class TestDeployGlobalConfigWhatIf(unittest.TestCase):
    """Layer 3 — the issue's own reproduction, hermetic (Windows only)."""

    SCRIPT = ".claude/configs/scripts/Deploy-GlobalConfig.ps1"

    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest(
                "Deploy-GlobalConfig.ps1 builds its paths with backslashes: on Linux a full "
                "run would be an empty success (all SKIP, exit 0)")
        cls.shell = _powershell()
        if not cls.shell:
            raise unittest.SkipTest("neither pwsh nor powershell is installed")
        cls.script = REPO_ROOT / cls.SCRIPT
        if not cls.script.is_file():
            raise unittest.SkipTest("%s not found" % cls.SCRIPT)

    def _deploy(self, home, *args):
        environment = os.environ.copy()
        environment["USERPROFILE"] = str(home)
        environment["HOME"] = str(home)
        return subprocess.run(
            [self.shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(self.script), *args],
            capture_output=True, text=True, errors="replace", env=environment, timeout=600)

    @staticmethod
    def _deployed_files(home):
        claude = Path(home) / ".claude"
        if not claude.exists():
            return []
        return [p for p in claude.rglob("*") if p.is_file()]

    def test_whatif_exits_non_zero_and_deploys_nothing(self):
        with tempfile.TemporaryDirectory(prefix="deploy-whatif-") as home:
            completed = self._deploy(home, "-WhatIf")
            self.assertNotEqual(completed.returncode, 0,
                                "-WhatIf must be refused, stdout: %s" % completed.stdout[-400:])
            self.assertIn("WhatIf", (completed.stdout + completed.stderr),
                          "the refusal must name the switch it refused")
            self.assertEqual(self._deployed_files(home), [],
                             "-WhatIf deployed files into the sandbox")

    def test_misspelled_switch_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="deploy-misspelt-") as home:
            completed = self._deploy(home, "-DryRunn")
            self.assertNotEqual(completed.returncode, 0,
                                "a misspelt -DryRun must be refused, stdout: %s" % completed.stdout[-400:])
            self.assertEqual(self._deployed_files(home), [],
                             "a misspelt switch deployed files into the sandbox")

    def test_dryrun_deploys_nothing(self):
        with tempfile.TemporaryDirectory(prefix="deploy-dryrun-") as home:
            completed = self._deploy(home, "-DryRun")
            self.assertEqual(completed.returncode, 0,
                             "-DryRun must stay the supported preview, stdout: %s" % completed.stdout[-400:])
            self.assertEqual(self._deployed_files(home), [],
                             "-DryRun deployed files into the sandbox")

    def test_control_a_real_deploy_is_visible(self):
        """The instrument must SEE a deployment: without it, the refusals prove nothing.

        The issue's own casualty is `~/.claude/settings.json`, so the settings
        target is the control. The `agents` target is the second one: it goes
        through Deploy-Files, the path every other target takes.
        """
        with tempfile.TemporaryDirectory(prefix="deploy-control-settings-") as home:
            completed = self._deploy(home, "-Target", "settings")
            self.assertEqual(completed.returncode, 0,
                             "the control deploy failed, stdout: %s" % completed.stdout[-400:])
            self.assertTrue((Path(home) / ".claude" / "settings.json").is_file(),
                            "the control deploy wrote no settings.json: "
                            "the harness cannot see the write the issue reports")
        with tempfile.TemporaryDirectory(prefix="deploy-control-agents-") as home:
            completed = self._deploy(home, "-Target", "agents")
            self.assertEqual(completed.returncode, 0,
                             "the control deploy failed, stdout: %s" % completed.stdout[-400:])
            self.assertTrue(self._deployed_files(home),
                            "the control deploy wrote nothing: the harness cannot see a deployment")


if __name__ == "__main__":
    unittest.main()
