"""Manifest-gated deck builder completeness and store contract tests."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from pptx import Presentation

from deliverable_render.cli.render_pptx import main as pptx_main
from deliverable_render.pptx.manifest import (
    DeckBuildError,
    DeckManifest,
    build_deck,
    enforce_completeness,
)
from deliverable_render.store import Record, Store

FIXTURES = Path(__file__).parent / "fixtures" / "deck"
TEMPLATE = FIXTURES / "synthetic_template.pptx"
STORE = Store.from_json(Path(__file__).parent / "fixtures" / "synthetic_store.json")


def test_public_cli_one_of_three_records_reports_uncovered_and_writes_deck(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fixtures = Path(__file__).parent / "fixtures" / "stores"
    output = tmp_path / "partial.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(fixtures / "communication_render.json"),
                "--document-paths",
                str(fixtures / "communication_paths.json"),
                "--manifest",
                str(fixtures / "communication_deck.json"),
                "--template",
                str(TEMPLATE),
                "--out",
                str(output),
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == (
        "render-pptx-deck: warning: uncovered_record_ids (2): "
        '["entry-1/thesis", "entry-1/publication"]; allow_empty blank slides: 0\n'
    )
    assert json.loads(captured.out)["slides_built"] == 1
    assert len(Presentation(output).slides) == 1


def _load_manifest(name: str) -> DeckManifest:
    return DeckManifest.from_mapping(json.loads((FIXTURES / name).read_text(encoding="utf-8")))


def _slide_titles(pptx_bytes: bytes) -> list[str]:
    presentation = Presentation(BytesIO(pptx_bytes))
    titles: list[str] = []
    for slide in presentation.slides:
        if slide.shapes.title is not None and slide.shapes.title.text:
            titles.append(slide.shapes.title.text)
    return titles


def _slide_body_text(slide: object) -> str:
    shapes = getattr(slide, "shapes", None)
    if shapes is None:
        return ""
    title_shape = shapes.title
    for shape in shapes:
        if shape == title_shape:
            continue
        if hasattr(shape, "text") and shape.text:
            return str(shape.text)
    return ""


def _slide_bodies(pptx_bytes: bytes) -> list[str]:
    presentation = Presentation(BytesIO(pptx_bytes))
    return [_slide_body_text(slide) for slide in presentation.slides]


def test_missing_successor_without_dropped_reason_fails_and_names_slide_id() -> None:
    prior = _load_manifest("manifest_v1.json")
    current = _load_manifest("manifest_v2_incomplete.json")

    with pytest.raises(DeckBuildError, match="slide_id 'risk'"):
        build_deck(TEMPLATE, current, STORE, prior=prior)


def test_dropped_reason_allows_build_and_counts_summary() -> None:
    prior = _load_manifest("manifest_v1.json")
    current = _load_manifest("manifest_v2_complete.json")

    pptx_bytes, summary = build_deck(TEMPLATE, current, STORE, prior=prior, template_dir=FIXTURES)

    assert summary.slides_built == 2
    assert summary.slides_carried == 2
    assert summary.slides_dropped_with_reason == 1
    assert summary.slides_missing_source == 0
    assert summary.as_dict() == {
        "slides_built": 2,
        "slides_carried": 2,
        "slides_dropped_with_reason": 1,
        "slides_missing_source": 0,
    }
    titles = _slide_titles(pptx_bytes)
    assert titles == ["Due Diligence Deck 2025", "Governance"]
    assert len(Presentation(BytesIO(pptx_bytes)).slides) == 2


def test_empty_store_query_fails_unless_allow_empty() -> None:
    manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "appendix",
                    "title": "Appendix",
                    "layout": "Title and Content",
                    "source": "record:does-not-exist",
                }
            ]
        }
    )

    with pytest.raises(DeckBuildError, match="slide_id 'appendix'") as exc_info:
        build_deck(TEMPLATE, manifest, STORE, template_dir=FIXTURES)
    message = str(exc_info.value)
    assert "'record:does-not-exist'" in message
    assert "candidate record IDs: record:gov-24, record:gov-25, record:risk-25" in message
    assert "uncovered record IDs: record:gov-24, record:gov-25, record:risk-25" in message

    with pytest.raises(DeckBuildError, match="slide_id 'appendix'") as empty_exc_info:
        build_deck(TEMPLATE, manifest, Store((), ()), template_dir=FIXTURES)
    empty_message = str(empty_exc_info.value)
    assert "candidate record IDs: (none)" in empty_message
    assert "uncovered record IDs: (none)" in empty_message

    all_covered_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "gov24",
                    "title": "Gov 24",
                    "layout": "Title and Content",
                    "source": "record:gov-24",
                },
                {
                    "slide_id": "gov25",
                    "title": "Gov 25",
                    "layout": "Title and Content",
                    "source": "record:gov-25",
                },
                {
                    "slide_id": "risk25",
                    "title": "Risk 25",
                    "layout": "Title and Content",
                    "source": "record:risk-25",
                },
                {
                    "slide_id": "appendix",
                    "title": "Appendix",
                    "layout": "Title and Content",
                    "source": "record:does-not-exist",
                },
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'appendix'") as covered_exc_info:
        build_deck(TEMPLATE, all_covered_manifest, STORE, template_dir=FIXTURES)
    covered_message = str(covered_exc_info.value)
    assert "candidate record IDs: record:gov-24, record:gov-25, record:risk-25" in covered_message
    assert "uncovered record IDs: (none)" in covered_message

    missing_static = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "appendix",
                    "title": "Appendix",
                    "layout": "Title and Content",
                    "source": "static:does-not-exist.txt",
                }
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'appendix'") as static_exc_info:
        build_deck(TEMPLATE, missing_static, STORE, template_dir=FIXTURES)
    assert "store query 'static:does-not-exist.txt' returned nothing" in str(static_exc_info.value)
    assert "candidate record IDs" not in str(static_exc_info.value)

    allowed = _load_manifest("manifest_allow_empty.json")
    _, summary = build_deck(TEMPLATE, allowed, STORE, template_dir=FIXTURES)
    assert summary.slides_missing_source == 1
    assert summary.slides_built == 1


def test_missing_record_diagnostic_prefix_boundaries_and_nested_mention_ids() -> None:
    store = Store(
        (
            Record("org/mention/alpha/thesis", "org/mention/alpha", "2025Q1", "Alpha", "Thesis"),
            Record(
                "org/mention/alpha/mention/new1",
                "org/mention/alpha",
                "2025Q1",
                "Alpha",
                "Updated mention",
            ),
            Record("org/thesis", "org", "2025Q1", "Org", "Parent org thesis"),
            Record("entry-1/mention/new1", "entry-1", "2025Q1", "Entry 1", "Entry 1 mention"),
            Record("entry-10/mention/other", "entry-10", "2025Q1", "Entry 10", "Entry 10 mention"),
        ),
        (),
    )

    nested_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "alpha-thesis",
                    "title": "Alpha Thesis",
                    "layout": "Title and Content",
                    "source": "record:org/mention/alpha/thesis",
                },
                {
                    "slide_id": "alpha-pub",
                    "title": "Alpha Publication",
                    "layout": "Title and Content",
                    "source": "record:org/mention/alpha/publication",
                },
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'alpha-pub'") as nested_exc:
        build_deck(TEMPLATE, nested_manifest, store)
    assert (
        "candidate record IDs: record:org/mention/alpha/mention/new1, "
        "record:org/mention/alpha/thesis; " in str(nested_exc.value)
    )

    boundary_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "entry-1-stale",
                    "title": "Entry 1",
                    "layout": "Title and Content",
                    "source": "record:entry-1/mention/old1",
                }
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'entry-1-stale'") as boundary_exc:
        build_deck(TEMPLATE, boundary_manifest, store)
    assert "candidate record IDs: record:entry-1/mention/new1; " in str(boundary_exc.value)

    for empty_prefix_source in ("record:/thesis", "record:/mention/abc"):
        empty_prefix_manifest = DeckManifest.from_mapping(
            {
                "slides": [
                    {
                        "slide_id": "empty-prefix",
                        "title": "Empty Prefix",
                        "layout": "Title and Content",
                        "source": empty_prefix_source,
                    }
                ]
            }
        )
        with pytest.raises(DeckBuildError, match="slide_id 'empty-prefix'") as empty_prefix_exc:
            build_deck(TEMPLATE, empty_prefix_manifest, store)
        assert (
            "candidate record IDs: record:org/mention/alpha/thesis, "
            "record:org/mention/alpha/mention/new1, record:org/thesis, "
            "record:entry-1/mention/new1, record:entry-10/mention/other; "
            in str(empty_prefix_exc.value)
        )


def test_produced_file_is_valid_presentation_without_office() -> None:
    manifest = _load_manifest("manifest_v1.json")
    pptx_bytes, summary = build_deck(TEMPLATE, manifest, STORE, template_dir=FIXTURES)

    presentation = Presentation(BytesIO(pptx_bytes))
    assert len(presentation.slides) == summary.slides_built == 3
    assert _slide_titles(pptx_bytes) == [
        "Due Diligence Deck",
        "Governance",
        "Risk Overview",
    ]
    assert _slide_bodies(pptx_bytes) == [
        "Synthetic due diligence deck fixture.",
        "Policy approved.",
        "No exceptions & no missing rows.",
    ]


@pytest.mark.parametrize("slide_count", [1, 2])
@pytest.mark.parametrize("as_bytes", [False, True])
def test_populated_template_is_rejected(tmp_path: Path, slide_count: int, as_bytes: bool) -> None:
    presentation = Presentation(TEMPLATE)
    for _ in range(slide_count):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "STALE TEMPLATE SLIDE"
    template = tmp_path / "populated.pptx"
    presentation.save(template)
    original = template.read_bytes()

    with pytest.raises(DeckBuildError, match=rf"template contains {slide_count} existing slide"):
        build_deck(
            original if as_bytes else template,
            _load_manifest("manifest_v1.json"),
            STORE,
            template_dir=FIXTURES,
        )

    assert template.read_bytes() == original


def test_populated_template_is_rejected_before_store_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import deliverable_render.pptx.manifest as manifest_module

    presentation = Presentation(TEMPLATE)
    presentation.slides.add_slide(presentation.slide_layouts[1])
    buffer = BytesIO()
    presentation.save(buffer)

    def unexpected_query(*args: object) -> None:
        pytest.fail("populated template reached store queries before rejection")

    monkeypatch.setattr(manifest_module, "_query_store", unexpected_query)
    with pytest.raises(DeckBuildError, match="template contains 1 existing slide"):
        build_deck(buffer.getvalue(), _load_manifest("manifest_v1.json"), STORE)


@pytest.mark.parametrize(
    "manifest_name", ["manifest_v1.json", "manifest_v2_complete.json", "manifest_allow_empty.json"]
)
def test_successful_deck_contains_exact_active_manifest_slides(manifest_name: str) -> None:
    manifest = _load_manifest(manifest_name)
    content, summary = build_deck(TEMPLATE, manifest, STORE, template_dir=FIXTURES)
    presentation = Presentation(BytesIO(content))

    assert _slide_titles(content) == [
        slide.title for slide in manifest.slides if slide.dropped_reason is None
    ]
    assert len(presentation.slides) == summary.slides_built


def test_empty_manifest_builds_no_slides() -> None:
    content, summary = build_deck(TEMPLATE, DeckManifest(()), STORE)
    assert len(Presentation(BytesIO(content)).slides) == summary.slides_built == 0


def test_unmanifested_slide_added_during_build_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import deliverable_render.pptx.manifest as manifest_module

    original = manifest_module._set_slide_title

    def add_extra_slide(slide: object, title: str) -> None:
        original(slide, title)
        presentation.slides.add_slide(presentation.slide_layouts[1])

    presentation = Presentation(TEMPLATE)
    monkeypatch.setattr(manifest_module, "_load_template", lambda _: presentation)
    monkeypatch.setattr(manifest_module, "_set_slide_title", add_extra_slide)
    with pytest.raises(DeckBuildError, match="slide count.*manifest"):
        build_deck(TEMPLATE, _load_manifest("manifest_v1.json"), STORE, template_dir=FIXTURES)


def test_malformed_manifest_rejects_non_boolean_allow_empty() -> None:
    with pytest.raises(DeckBuildError, match="allow_empty must be a boolean"):
        DeckManifest.from_mapping(
            {
                "slides": [
                    {
                        "slide_id": "appendix",
                        "title": "Appendix",
                        "layout": "Title and Content",
                        "source": "record:gov-24",
                        "allow_empty": "false",
                    }
                ]
            }
        )


def test_malformed_manifest_rejects_non_string_source() -> None:
    with pytest.raises(DeckBuildError, match="source must be a string"):
        DeckManifest.from_mapping(
            {
                "slides": [
                    {
                        "slide_id": "appendix",
                        "title": "Appendix",
                        "layout": "Title and Content",
                        "source": None,
                    }
                ]
            }
        )


def test_static_asset_path_traversal_rejected() -> None:
    manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "leak",
                    "title": "Leak",
                    "layout": "Title and Content",
                    "source": "static:../cover_blurb.txt",
                }
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="relative path"):
        build_deck(TEMPLATE, manifest, STORE, template_dir=FIXTURES)


def test_deliberate_break_gate_must_fail_then_restore() -> None:
    """Deliberate-break gate: disabling the completeness check must let a bad build through."""
    prior = _load_manifest("manifest_v1.json")
    current = _load_manifest("manifest_v2_incomplete.json")

    original = enforce_completeness

    def noop(_prior: DeckManifest, _current: DeckManifest) -> None:
        return None

    import deliverable_render.pptx.manifest as manifest_module

    manifest_module.enforce_completeness = noop  # type: ignore[assignment]
    try:
        _, summary = build_deck(TEMPLATE, current, STORE, prior=prior, template_dir=FIXTURES)
        assert summary.slides_dropped_with_reason == 0
    finally:
        manifest_module.enforce_completeness = original

    with pytest.raises(DeckBuildError, match="slide_id 'risk'"):
        build_deck(TEMPLATE, current, STORE, prior=prior, template_dir=FIXTURES)


@pytest.mark.parametrize(
    ("slides", "expected"),
    [
        ([], ("gov-24", "gov-25", "risk-25")),
        ([{"source": "record:gov-24"}], ("gov-25", "risk-25")),
        (
            [{"source": "record:gov-24", "dropped_reason": "retired"}],
            ("gov-24", "gov-25", "risk-25"),
        ),
        ([{"source": "static:gov-24"}], ("gov-24", "gov-25", "risk-25")),
        ([{"source": "record:gov-24"}, {"source": "record:gov-24"}], ("gov-25", "risk-25")),
        ([{"source": "record:unknown", "allow_empty": True}], ("gov-24", "gov-25", "risk-25")),
        (
            [
                {"source": "record:gov-25"},
                {"source": "record:risk-25"},
                {"source": "record:gov-24"},
            ],
            (),
        ),
    ],
)
def test_uncovered_record_ids_follow_active_record_sources(
    slides: list[dict[str, object]], expected: tuple[str, ...]
) -> None:
    from deliverable_render.pptx.manifest import uncovered_record_ids

    manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {"slide_id": str(i), "title": "Content", "layout": "Title and Content", **slide}
                for i, slide in enumerate(slides)
            ]
        }
    )
    assert uncovered_record_ids(manifest, STORE) == expected


def test_uncovered_record_ids_empty_store() -> None:
    from deliverable_render.pptx.manifest import uncovered_record_ids

    assert uncovered_record_ids(DeckManifest(()), Store((), ())) == ()
