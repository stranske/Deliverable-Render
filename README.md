# Deliverable-Render

Turn a structured store into the deliverables people actually read: a deep-linked static HTML hub, a manifest-gated PowerPoint deck, and a Word memo. One renderer set, three output shapes, no server and no database.

**Why this repo exists.** An inventory of the owner's work environment (2026-09-04) found the same renderer written three times in two languages, with a fourth about to be started, and found recurring slide decks assembled by hand for nearly every manager with only two exceptions. Both are duplicated work with a proven pattern sitting next to them. This repo generalizes the pattern once.

**Hard constraints, taken from that environment rather than assumed.**

- **Viewing** an output must never require a hosted service. Every deliverable is a file: an HTML page opened directly from a shared folder, a `.pptx`, a `.docx`, or a spreadsheet. That is a property of the output, and it holds regardless of where the renderer runs.
- **Rendering** may eventually run wherever it runs best. Nothing server-hosted or database-backed exists in the target environment today, so the renderers are built to run as a local command; but this is a current constraint, not a permanent one, and the owner intends to seek an accommodation from the work IT team where a hosted component would genuinely serve a goal a local command cannot. Where that case arises, record the goal, why local-first cannot reach it, and the specific accommodation required, rather than dropping the capability.
- Local-file deep links must work. A rendered hub links to a specific page of a specific local source document, and that is the one-click verification path the whole approach depends on. `render-html-hub` and `render-metrics` warn when a **cited** source file is absent on the build machine (each missing ID once); `--strict` refuses to publish until those files are present. A missing document-path map entry still fails validation before render.
- WebAssembly is unverified in that environment. Nothing here may depend on Pyodide or stlite until a probe proves it loads there.
- Synthetic and public inputs only in this repository. No proprietary material is ever committed or used in tests.

## Render a store from another repository

A store written by another repository opts into cross-repo rules by setting top-level `"schema_version": "render-store/v1"`. Stores without `schema_version` keep the unversioned rules unchanged; any other `schema_version` value fails validation with code `schema-version` at `/schema_version`.

- **`fact_ref` rule:** in a `render-store/v1` store, a native `evidence-object/v1` pointer's `fact_ref` names the upstream fact (any non-empty string, such as `var:<64 hex>`) instead of having to match the enclosing `entries/<id>/mentions/<n>` path. Validation accepts it without rewriting, while adaptation into `Store` and rendered HTML discards it. Zero-based `locator.page` indices still render as one-based `#page=<n>` links.
- **`--document-root`:** pass `--document-root <folder>` to `render-html-hub` to resolve relative paths in `--document-paths` (such as `source/<sha256>.pdf`) against that folder. Containment applies to relative paths only: relative paths resolving to or outside the root are refused, while absolute paths remain accepted as given; omitting `--document-root` keeps the absolute-path requirement.
- **`--link-mode relative`:** opt-in on `render-html-hub` only; requires `--document-root`. Evidence links become percent-encoded paths relative to the output folder (the parent of `--out`), with `#page=<n>` unchanged, so copying the hub and its sources together keeps links working. The default `absolute` mode still emits `file://` URIs. Sources that cannot be expressed relative to the output folder are refused with a message naming the source ID.

```bash
render-html-hub --store store.json --document-paths document-paths.json \
  --document-root . --out hub.html

# Relative links for a folder you may move or share (hub and sources stay together):
render-html-hub --store store.json --document-paths document-paths.json \
  --document-root . --link-mode relative --out hub.html
```

Manual check (2026-12-31): not exercised in this environment — confirm locally that opening `hub.html` from disk and following a `source/…pdf#page=N` link lands on page N in your browser.

### Upstream store fixture

`tests/fixtures/upstream/mosaic-output/` holds a committed copy of the folder
`stranske/Manager-Mosaic` writes when `mosaic-import` joins two reference runs
from `stranske/Doc-Lineage` and `stranske/Inv-Man-Intake`: `render-store.json`,
`document-paths.json`, `mosaic-records.jsonl`, and hashed PDFs under `source/`.
Pin commits live in `tests/fixtures/upstream/PINS.json`.

Regenerate the folder from those pins (network and git required; not run in CI):

```bash
python scripts/refresh_upstream_fixtures.py
```

`interop/joins.json` declares join **J3** at stage `fixtures`: this repository
proves it can validate and render that committed store, with
`tests/store/test_join_mosaic_output.py::test_committed_store_renders_a_link_to_each_source_page`
as the named check.

## Shape

```
render/store        the structured-store contract this repo consumes (records, evidence pointers, identity)
render/html         deep-linked single-page hub renderer
render/pptx         manifest-gated deck builder: a prior slide with no successor and no recorded reason fails the build
render/docx         memo renderer
render/probe        capability probes an operator can run in a locked-down environment and send back
                    (`python -m deliverable_render.probe.build_probe --out probe.html`)
```

## Interoperability

The renderer's compact store contract is aligned with the fleet's shared formats
in `docs/contracts/` (run records, artifact manifests, evidence objects, identity
conventions). The communication-synthesis format has a documented adapter below.

### Communication-synthesis rendering profile

The communication-synthesis format uses `fund`, `periods`, `entries`,
`themes`, `documents`, and `gaps`. The local commands below validate it, then
adapt it to the existing renderer inputs. Supply the local document paths
explicitly in JSON, keyed by source ID. For a DOCX memo, also supply reviewed
period IDs and change/continuity rows; the source format does not contain
change tiers or prior memo text.

```bash
render-html-hub --store tests/fixtures/stores/communication_render.json \
  --document-paths tests/fixtures/stores/communication_paths.json --out hub.html
render-pptx-deck --store tests/fixtures/stores/communication_render.json \
  --document-paths tests/fixtures/stores/communication_paths.json \
  --manifest tests/fixtures/stores/communication_deck.json \
  --template tests/fixtures/deck/synthetic_template.pptx --out deck.pptx
render-docx-memo --profile communication-synthesis \
  --store tests/fixtures/stores/communication_render.json \
  --document-paths tests/fixtures/stores/communication_paths.json \
  --memo-overlay tests/fixtures/stores/communication_memo.json --out memo.docx
```

The HTML page contains local-file evidence links and no network resources.
The deck requires an explicit manifest and template. The synthesis-profile
commands leave an existing output alone unless `--force` is supplied. See
`docs/STRUCTURED_STORE_VALIDATION.md` for mapping diagnostics and record IDs.

PowerPoint templates must contain layouts only, with no existing slides. The
builder rejects populated templates before assembling the deck; every output
slide must come from an active manifest entry, in manifest order. The CLI reports
this template error with exit code 2 and preserves an existing output even with
`--force`.

Every successful `render-pptx-deck` invocation prints a JSON build report to stdout
with `slides_built`, `slides_carried`, `slides_dropped_with_reason`, and
`slides_missing_source`, including zero values. A stderr warning lists the count
and IDs of store records absent from active `record:<id>` slide sources, and the
number of blank slides built under `allow_empty`. Dropped slides and static assets
do not cover store records. Partial decks remain allowed by default. Add
`--strict` to require all store records to be covered: uncovered records return
exit 2 before publication, preserving existing outputs even with `--force`.
Blank slides explicitly permitted by `allow_empty` still warn in strict mode.

`render-html-hub` adds `--strict` to reject publication when any cited evidence
source file is missing locally; the default mode still writes the hub and prints
missing cited IDs on stderr. `render-metrics` applies the same gate and reports
checked/missing counts over cited return sources only.

## Offline HTML hub

```python
from pathlib import Path
from deliverable_render import RenderSpec, render_html
from deliverable_render.store import Store

store = Store.from_json("tests/fixtures/synthetic_store.json")
spec = RenderSpec(
    title="Synthetic evidence hub",
    document_url_template="file://{path}#page={page}",
    view="grid",
)
Path("hub.html").write_text(render_html(store, spec), encoding="utf-8")
```

`view="list"` is the default; `view="grid"` groups records by section and period.
Each page renders one view. When `document_url_template` is set, it renders one
source link per evidence pointer, including multiple pointers on a record. Unlike
the initial renderer, it does not append a
second view automatically. Records without evidence remain visible. An empty grid
falls back to the empty records table.

Set `document_url_template` to a local-file template as above, or to a document
system template such as `https://documents.example.invalid{path}#page={page}`.
The template changes only navigational links, never page resource loading. UNC
sources (`\\server\share\f.pdf` or `//server/share/f.pdf`) render as
`file://server/share/f.pdf` under a `file://` template; under a document-system
template the configured host is kept and the server becomes the first path segment,
for example `https://documents.example.invalid/server/share/f.pdf#page=3`. Leaving
it unset retains plain-text evidence. All referenced document IDs are validated in
either mode. The synthetic paths are illustrative and do not identify real files.

The saved `tests/fixtures/expected_list.html` and `expected_grid.html` are golden
reference artifacts for the synthetic JSON store. `tests/test_render_html_offline.py`
compares parsed structure and content, validates the saved pages without executing
JavaScript, and checks both link modes. These goldens are committed references;
tests never regenerate them. Review intentional renderer changes before updating
both files. Current Edge, Chrome, Firefox and Safari support the HTML5/ES2015
baseline; the tables and links remain available with JavaScript disabled.
