# Keys in public GitHub texts

`scripts/security/scan-public-texts.py` looks for our keys in issues, pull requests and comments of
the two repositories. The `secret-scan` gate reads commits only.

```text
python scripts/security/scan-public-texts.py            # texts changed in the last 2 days, about 7 requests
python scripts/security/scan-public-texts.py --full     # every text, about 450 requests and 10 minutes
```

`KNOWN` is a value of this seat's key files. `SHAPE` looks like a key and may be a false alarm: read
the place before acting. The output holds places, names and fingerprints, never a value. Exit 1 means
the reading was incomplete or no key file was found: it is not a clean result.

## Keys this seat does not hold

A key without a recognisable shape (a bare 32-character vLLM key, for instance) is found only by a
seat that knows it. A lane shares fingerprints instead of values, by RooSync message:

```text
python scripts/security/scan-public-texts.py --print-fingerprints [--secrets-file <file>]
```

The seat that scans adds these `NAME FINGERPRINT` lines to `~/.roo-state-manager/key-fingerprints.txt`
(read by default; `--fingerprints-file` names another one). A fingerprint is the first 8 characters of
the value's sha256; a value under 12 characters is not looked for. Keep the list off GitHub.

## What to do with a find

1. **Does the key still work?** Measure it on the service that owns it, status code only, and only
   with a key this seat already uses. For another lane's key, give its owner the fingerprint.
2. **It works: revoke it first.** Its owner does it, at once. Public GitHub events are archived by
   third parties, so removing the text does not close the leak. Say nothing on GitHub while the key works.
3. **Remove the text.** Editing is not enough: the edit history stays public. For a comment, post a
   masked copy that names the original, read it back, delete the original, check the 404. The body of
   an issue or pull request cannot be deleted: mask it, and only the repository owner can remove the
   earlier versions, from the web page.
4. **Read the service's access logs** from the date of the text, to know whether somebody used the key.
   That answer decides whether other keys must be renewed.

## What it does not read

A shape made of plain words (a password without a digit in a connection string) is taken for a sample;
only a key file finds it. Also not read: the body of a pull request review (GitHub has no
repository-wide list), earlier versions of an edited text, and any other repository unless named with
`--repo OWNER/NAME`.
