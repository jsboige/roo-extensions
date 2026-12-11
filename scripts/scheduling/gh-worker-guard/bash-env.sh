# #5206 -- sourced by every non-interactive Git Bash of the scheduled Worker
# (BASH_ENV, exported by Enable-GhWorkerGuard in start-claude-worker.ps1).
# Git's bash.exe rebuilds PATH as /mingw64/bin:/usr/bin:~/bin:<the PATH it was
# given>, so a ~/bin/gh would stand ahead of the guard directory (measured
# 2026-12-09). This file puts the directory of this file back first. It runs
# again in every nested bash, so it is idempotent. LF, and it must stay so.
# BASH_ENV may carry this file as a Windows path. Two things are then measured
# (2026-12-09): cutting such a path at its last slash cuts nothing while it
# still holds backslashes, and a path in C:/form cannot go on PATH at all (the
# colon of the drive letter is the separator of PATH: C:/x/y reads as "C" and
# "/x/y"). So: backslashes first, then the cut, then the /c/ form.
_gh_guard_dir="${BASH_SOURCE[0]}"
_gh_guard_dir="${_gh_guard_dir//\\//}"
case "$_gh_guard_dir" in
  */*) _gh_guard_dir="${_gh_guard_dir%/*}" ;;
  *) _gh_guard_dir='' ;;
esac
case "$_gh_guard_dir" in
  [A-Za-z]:/*)
    _gh_guard_drive="${_gh_guard_dir:0:1}"
    _gh_guard_dir="/${_gh_guard_drive,,}${_gh_guard_dir:2}"
    ;;
esac
case "$_gh_guard_dir" in
  ?*)
    case "$PATH" in
      "${_gh_guard_dir}:"*) ;;
      *) PATH="${_gh_guard_dir}:$PATH" ;;
    esac
    export PATH
    ;;
esac
unset _gh_guard_dir _gh_guard_drive
