# Administrator package validation (issue #5977)

The validator is a **non-elevated, offline check**. It does not execute a gesture,
register a task, open UAC, prove a human approved anything, or establish that a
dry-run actually ran. Do not install an elevated runner from this document.

A version 1 JSON object has exactly `version`, `id`, `gesture`, `params`, and
`dry_run`. The entire UTF-8 JSON file is limited to 131,072 bytes, including
escaping and whitespace. The ID is a canonical lowercase UUID. `probe` takes an empty `params`
object. `task-state` requires `task` and `state`; its allowlist is empty, so no
task is accepted until a reviewed change explicitly adds one. No package can
contain a command. Unknown fields, malformed JSON and duplicate fields fail closed.

`dry_run` has exactly `output` (a nonempty report, at most 65,536 characters)
and `sha256`. Calculate the digest with `digest_content` after filling the report;
the digest covers the version, ID, gesture, parameters and report using canonical
JSON. A mismatch is rejected. This detects a change **relative to the supplied
digest**, but an untrusted author can recompute it; it is not an authenticated
attestation. The future runner needs its own protected-copy and pre-announced
batch fingerprint checks before any elevated execution.

The validator rejects certain recognizable credential shapes, not every possible
secret or encoding. Package authors must still exclude all secrets; this check is
not a general secret scanner. It also refuses harmless wording that looks like a
credential, such as `Registry key: HKLM`: reword the report. The command-line
interface names the refused rule, from a fixed list, and never prints package contents.

```text
python scripts/security/validate-admin-package.py <package.json>
```

Exit 0 means the structural checks succeeded, not that execution is authorized.
The runtime, dry-run production, independent verification and UAC release are
separate future work.
