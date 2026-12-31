# Structured-store validation

Run `validate-structured-store path/to/store.json` (or
`python scripts/validate_structured_store.py path/to/store.json` in a checkout).
It reads the file without changing it and exits nonzero for malformed input,
unresolved references, suspected currency-substitution remnants, or evidence
that cannot satisfy the fleet's `evidence-object/v1` contract. It does not
render output or upload data.

This is the communication-synthesis format: `fund` is an object and
`periods`, `entries`, `themes`, `documents`, and `gaps` are arrays.
Periods and entries need unique nonempty `id` fields. Each entry's nested
`mentions[].q` refers to a period ID; optional `mentions[].entry_id` refers
to an entry ID. `entries[].first/last` and `themes[].periods` also refer to
period IDs when supplied. This follows the source's nested shape: the source
does **not** describe a `mentions` field on the top-level entries list
referencing entry IDs. An explicit entry reference is supported where producers
provide one, while the documented `q` join is always checked.

Document identities must also be unique. The validator and renderer both use
`documents[].stable_id` when that field is present, otherwise `documents[].name`.

An evidence pointer in `mentions[].src` or `entries[].pub.src` must contain
`stable_id` (or `source_id`), `method`, and `quote` (or `excerpt`, which
may explicitly be null). The validator deterministically derives an
`evidence_id` and enclosing `fact_ref`, retains one-based page numbers in
`locator.page`, and validates the result against a packaged copy of the shared
schema. A native `evidence-object/v1` (identified by `schema_version`) can be
supplied directly; its `locator.page` and `document_ref.page` use zero-based
indexes, including page 0. Compact legacy pointers remain one-based. Native `locator.page` must be a nonnegative integer. Optional `document_ref.page` may
also use a whole-valued JSON decimal such as `9.0`. When supplied, its numeric
value must equal `locator.page`. A contradiction fails with `evidence-page-conflict` at the pointer's
`locator.page`, naming both values. The shared projection also rejects it before
HTML, PPTX, or DOCX publication, including replacement with `--force`; no page
is guessed or repaired. Native pointers without `document_ref` remain supported.
When a native pointer carries a content-addressed `source_id` (64-character
hexadecimal SHA-256) and a `document_ref.sha256` field, both digests must agree.
A mismatch fails with `evidence-digest-conflict` at the pointer's
`document_ref/sha256`, naming `source_id` and `document_ref.sha256`. Legacy
identifiers such as `doc-1` are not compared to `document_ref.sha256`. The shared
projection and `communication._evidence` reject digest conflicts before HTML,
PPTX, or DOCX publication, including replacement with `--force`; no digest is
chosen from the conflicting fields.
The `communication._evidence` adapter converts native `locator.page` to the one-based
`EvidencePointer.page` exactly once for HTML and PPTX rendering. Validation and
projection preserve native pages and provenance without mutating the input.
Negative, boolean, non-integer, and missing pages fail validation for both forms.
A bare source
name cannot provide extraction method or excerpt, so it fails with an explicit
projection diagnostic; no provenance is invented.

The dollar heuristic flags `B` or `$B` in monetary fields such as `size`,
`peak`, or `amount`, and in monetary phrases such as “capital of B”.
It is a suspicion, not an attempt to reconstruct the missing number. A ticker
`B`, a class B rating, and a valid `$36B` are accepted. Unknown monetary
contexts cannot be conclusively inferred from a single damaged file; review
such data against its source before relying on it.

Existing `Store` and `StructuredStore` loaders for renderer input remain
unchanged. This semantic validator is an explicit gate for the separate
communication-synthesis format. The `communication-synthesis` rendering profile
validates that format before projecting it into the existing HTML/PPTX `Store`.
The renderer also requires an explicit JSON document-path map, keyed by each
`documents[].stable_id` (or `name` when no stable ID exists). A missing map or
a citation without a valid page in its input representation fails before
publishing output (native: nonnegative zero-based; compact legacy: positive
one-based).
Paths are operator supplied and must be absolute local paths. The adapter does
not infer a path from a document name or require that a path exists on the
machine that builds the deliverable. A missing map entry for a declared document
is a validation failure before render. A present map entry whose path is absent
on the build machine is local availability: `render-html-hub` and
`render-metrics` collect distinct evidence `source_id` values from rendered
records, match them to mapped paths, and warn on stderr when a cited source
file is missing (naming each ID once). Add `--strict` to refuse publication in
that case; an existing `--out` file is left unchanged even with `--force`.
Uncited documents with missing local files do not trigger the missing-link
warning.
For `render-store/v1` stores, `render-html-hub` also checks each mapping whose
key is a 64-character hexadecimal content hash: when the mapped path is present
on the build machine, its SHA-256 must match that key before any hub is
published (including with `--force`). Missing paths, absolute paths intended for
another machine, and legacy identifiers such as `doc-1` keep the prior behavior
without a digest comparison. Python callers can use
`adapt_profile(store_path, paths_path)` from
`deliverable_render.store.communication` as the single validated adapter entry
point used by the HTML and PPTX commands.

Record IDs for a deck manifest are keyed on the required `entries[].id`, never
on array positions. An entry with a thesis becomes `record:<entry-id>/thesis`,
and a publication with nonempty `detail` or `state` becomes
`record:<entry-id>/publication`, whether or not `pub` includes `src` evidence.
Each mention
becomes `record:<entry-id>/mention/<key>`, where `<key>` is the first 16 hex
digits of a SHA-256 over the mention's period (`q`), `text`, and evidence
source ID and page (or no source). The key excludes array indexes and the
generated `fact_ref`/`evidence_id`, so inserting or reordering entries or
mentions does not move a slide to a different record. If two records resolve to
the same ID (for example, two mentions in one entry with equal period, text,
source and page), the adapter fails with `record ID collision`, naming both
input locations, before any output is written.

Manifests written for the former positional scheme
(`record:entry-<n>-mention-<m>`, `record:entry-<n>-thesis`,
`record:entry-<n>-publication`) are not migrated or aliased. A build that cites
one fails before publication, naming the slide and the source, and an existing
output file is left unchanged even with `--force`. Replace the source with the
entry-keyed ID; `render-pptx-deck` lists uncovered IDs in its warning. A legacy
compact Store that names a record this way explicitly still resolves.
The compact rendering model retains source ID, page, and excerpt for HTML
links; it does not include every provenance field from evidence-object/v1.

DOCX change/continuity memo rows require a reviewed JSON overlay with
`period_prior`, `period_current` (distinct IDs from the source's `periods`),
`changes` and optional `continuity`. The rows use the existing
`StructuredStore` fields. The adapter never infers a change tier, previous
text, or continuity from mentions. A change memo with no T1/T2 rows fails
without publishing a file. Existing legacy memo input remains supported.

Optional overlay provenance pins the reviewed prose to a store snapshot:
`store_sha256` (hex or `sha256:` prefix) must match the `--store` file digest,
and per-row `source` / `record_ids` entries may cite adapted `record:<id>`
values from the communication store. Mismatched digests or absent record IDs
raise `CommunicationRenderError` before any `.docx` is written (including with
`--force`). When an overlay is unpinned or a row's monetary figures diverge
from matching store records, `render-docx-memo` prints a clear warning to
`stderr` by default so paraphrased reviewed prose still renders; `--strict`
rejects unpinned or divergent overlays with exit code `2` and leaves any
existing `--out` file unchanged. Monetary comparison treats an explicit minus
as part of the amount: ASCII hyphen-minus (`U+002D`) and Unicode minus
(`U+2212`) are equivalent, and a sign may appear immediately before the
currency marker (`-$36B`, `−$36B`), between the marker and digits (`$-36B`),
or after a currency code with separating space (`USD -36B`). A hyphen that only
joins a numeric range (`$30B-$36B`) or a word (`year-over-year`) is not a sign;
parenthetical accounting notation is not inferred as negative.

`render-metrics` (`adapt_metric_facts`) applies the same optional identity rules
to embedded evidence on metric facts and on cited input returns. When present,
`evidence.entity_ref` must match the enclosing fact's `entity_ref`, and
`evidence.document_ref.sha256` must match `evidence.source_id` for 64-character
hex digests. Diagnostics name the variable (or cited return) and both conflicting
fields. A mismatch makes `render-metrics` exit `2` before writing `--out`, leaving
any previous output unchanged even when `--force` is supplied. After adaptation,
the command prints a checked/missing count over **cited** return sources only
(those referenced by rendered metric records), lists missing cited IDs on stderr,
and honors the same `--strict` local-availability gate as `render-html-hub`.
