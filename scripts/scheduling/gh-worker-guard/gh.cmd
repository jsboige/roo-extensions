@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "GH_GUARD_DIR=%~dp0"
rem #5206 -- gh shim of the scheduled Worker, cmd flavour (PowerShell runs the
rem gh.ps1 file next to this one, Git Bash the "gh" file).
rem ONE decision point: every command goes to gh-worker-guard.ps1, and nothing
rem runs before it has said yes. No label of this file leads past the decision
rem line, and none may: the argument text is parsed again on every line that
rem carries it, and a label is a place a crafted text could jump to.
rem The decision script reads the ORIGINAL argument text from GH_GUARD_RAW (the
rem arguments cannot follow it on the command line of powershell.exe, which
rem fails on a lone dash anywhere before the script runs). The capture line
rem opens with NO quote. With one, a quote inside an argument flips the parity
rem of the rest of the line, and an ampersand there is then executed (measured
rem 2026-12-09). Without it the capture line and the run line read the same
rem text in the same state, so the decision judges exactly what the real gh
rem receives. A caret at the very end of the text continues its line onto the
rem next one: each line that carries the text is followed by the same comment,
rem so both continue the same way, and the decision refuses that comment name.
rem stdin is closed for the decision so that it cannot eat the body meant for
rem gh. No decision script, no run: powershell.exe -File on a missing file
rem exits with code 0.
rem Never put this directory first on PATH by hand: outside the Worker session
rem WORKER_GH_REAL is not set and every call is refused.
rem Keep this file CRLF (see .gitattributes). A comment line is parsed like any
rem other: keep the comments free of percent signs, carets, ampersands and the
rem other command separators.
if not defined WORKER_GH_REAL goto refuse_no_target
if not exist "%GH_GUARD_DIR%gh-worker-guard.ps1" goto refuse_no_decision
set GH_GUARD_RAW= %*
rem gh-guard-end-of-arguments
if not defined GH_GUARD_RAW goto refuse_no_capture
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -OutputFormat Text -File "%GH_GUARD_DIR%gh-worker-guard.ps1" < NUL
if errorlevel 1 exit /b 1
"%WORKER_GH_REAL%" %*
rem gh-guard-end-of-arguments
exit /b %ERRORLEVEL%

:refuse_no_capture
>&2 echo gh-worker-guard (#5206): REFUSED -- the argument text did not reach the decision script (GH_GUARD_RAW is empty): the guard cannot judge this command, so it does not run.
exit /b 1

:refuse_no_decision
>&2 echo gh-worker-guard (#5206): REFUSED -- the decision script gh-worker-guard.ps1 is missing: the guard cannot judge this command, so it does not run.
exit /b 1

:refuse_no_target
>&2 echo gh-worker-guard (#5206): REFUSED -- WORKER_GH_REAL is not set: this shim has no real gh to call. It only runs inside the scheduled Worker session.
exit /b 1
