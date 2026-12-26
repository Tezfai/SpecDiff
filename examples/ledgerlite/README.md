# LedgerLite: synthetic example data

LedgerLite is a **fictional** product. Everything here was written for SpecDiff; none of it comes from a real
company or customer. It gives SpecDiff a small case where the right answers are known.

| Path | Contents | May SpecDiff read it as input? |
|---|---|---|
| `specs/security-v1.md`, `security-v2.md` | two versions of a requirements document | Yes, as specifications |
| `repo/` | sample code, test, doc and config that still follow v1 | Yes, as the repository |
| `expected.json` | hand-written answer key | **No.** Tests and evaluations only |
| `README.md` | this file | **No** |

`repo/` is the repository root, so paths in the key look like `app/auth/session.py`. Never ingest the parent
folder: that would hand SpecDiff the answers. `repo/` must not contain hints either; a test enforces this.

## What the cases cover

| Case | v1 → v2 | Expected result |
|---|---|---|
| `idle-timeout` | SEC-017 → SEC-031 | the main demo: moved, renumbered, 60 → 15 min, should → shall, new refresh-token rule; stale code, tests, docs and config |
| `unchanged` | SEC-009 → SEC-009 | nothing to report |
| `moved-only` | SEC-018 → SEC-018 | same text in a new section; looks similar to the idle timeout |
| `cosmetic-rewrite` | SEC-021 → SEC-021 | not material |
| `equivalent-units` | SEC-022 → SEC-022 | not material: 1 hour = 60 minutes |
| `ambiguous` | SEC-024 → SEC-024 | uncertain: abstain |
| `split` | SEC-030 → SEC-040 + SEC-041 | not material |
| `merge` | SEC-025 + SEC-026 → SEC-045 | not material |
| `removed` | SEC-012 → none | material; one doc line is now wrong |
| `added` | none → SEC-012 | material; the old ID is **reused** for an unrelated rule; no evidence in the repository |

The repository also contains traps: `3600` and `60 minutes` appear in places that have nothing to do with the
idle timeout.

## Answer key format

- `requirements`: every requirement by version and ID, with its section, lines and exact text.
- `cases`: every requirement belongs to exactly one case per version.
  - `relationship`: `same`, `split`, `merge`, `added` or `removed`. `same` means the same evolving requirement,
    not identical text; it also has `renumbered` and `moved`.
  - `materiality`: `material`, `non_material` or `uncertain`.
  - `change_types`: names from a fixed list, see `backend/tests/test_ledgerlite.py`. Empty means unchanged or uncertain.
  - `facts`: values deterministic code should extract. Present only where they matter.
  - `impacts`: lines that need review. `not_impacted`: related or similar lines that must not be reported. Lines in
    neither list are unlabeled, not confirmed safe.
- Lines start at 1 and include both ends. `text` is those complete lines joined with `\n`.

## Changing the corpus

Edit the files and the key together, then run `scripts/check.py` (see the root README). Tests compare every
reference with the files, and also run LedgerLite's own tests. Those tests **should pass**: the code is consistent
with v1, which is why nobody would notice it is outdated. Do not "fix" it to match v2. Do not change a label to
suit a detector; if a label is wrong, say so when you change it.
