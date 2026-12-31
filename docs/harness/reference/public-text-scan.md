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

Each seat knows only its own keys, so a seat with other key files finds other leaks:
`--secrets-file <file>`.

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
