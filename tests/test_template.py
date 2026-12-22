from pathlib import Path

import pytest
from pydantic import ValidationError

from app.load_template import read_template
from docengine.template import Lang, TemplateConfig, merge_templates, missing_fields

TEMPLATE_FILES = sorted((Path(__file__).parent.parent / "templates").glob("*.yaml"))


def config(**data) -> TemplateConfig:
    return TemplateConfig.model_validate(data)


def test_empty_config_is_valid():
    assert config().body.font is None


@pytest.mark.parametrize(
    "data",
    [
        {"body": {"fontt": "Arial"}},
        {"body": {"size_pt": 0}},
        {"page": {"margins": {"top_mm": -1}}},
        {"volume": {"min_pages": 80, "max_pages": 70}},
        {"sections": [{"key": "title"}, {"key": "title"}]},
        {"headings": {"level1": {"numbering": "bob"}}},
        {"tables": {"label": "{unknown}-jadval"}},
    ],
)
def test_invalid_config_is_rejected(data):
    with pytest.raises(ValidationError):
        config(**data)


def test_merge_prefers_specific_and_keeps_general_when_empty():
    common = config(
        body={"font": "Arial", "size_pt": 12, "line_spacing": 1.5},
        page={"margins": {"left_mm": 30, "right_mm": 10}},
        sections=[{"key": "title"}, {"key": "contents"}],
    )
    university = config(body={"size_pt": 14}, page={"margins": {"right_mm": 20}})
    faculty = config(body={"font": "Times New Roman"}, sections=[{"key": "introduction"}])

    merged = merge_templates(common, university, faculty)

    assert merged.body.font == "Times New Roman"
    assert merged.body.size_pt == 14
    assert merged.body.line_spacing == 1.5
    assert (merged.page.margins.left_mm, merged.page.margins.right_mm) == (30, 20)
    assert [s.key for s in merged.sections] == ["introduction"]
    assert common.body.size_pt == 12


def test_merge_keeps_false_and_zero():
    common = config(headings={"level1": {"bold": True, "space_after_pt": 12}})
    specific = config(headings={"level1": {"bold": False, "space_after_pt": 0}})
    merged = merge_templates(common, specific).headings.level1
    assert merged.bold is False
    assert merged.space_after_pt == 0


def test_merge_rejects_contradicting_result():
    with pytest.raises(ValidationError):
        merge_templates(config(volume={"min_pages": 90}), config(volume={"max_pages": 80}))


def test_missing_fields_names_empty_values():
    data = config(
        body={"font": "Arial"},
        sections=[{"key": "title"}, {"key": "contents", "names": {"ru": ["ОГЛАВЛЕНИЕ"]}}],
    )
    missing = missing_fields(data, Lang.UZ_LATN)
    assert "body.font" not in missing
    assert "body.size_pt" in missing
    assert "page.margins.top_mm" in missing
    assert "sections.contents.names.uz-latn" in missing
    assert "sections.title.names.uz-latn" not in missing
    assert "sections.contents.names.ru" not in missing_fields(data, Lang.RU)


@pytest.mark.parametrize("path", TEMPLATE_FILES, ids=lambda p: p.stem)
def test_template_files_are_valid(path):
    data = read_template(path)
    assert path.name.endswith(f".{data.lang}.yaml")
    assert TemplateConfig.model_validate(data.config.to_json()) == data.config


def test_common_files_hold_the_whole_requirement():
    """The requirement is the same for every university, in every language."""
    assert sorted(path.name for path in Path("templates").glob("*.yaml")) == [
        "umumiy.ru.yaml",
        "umumiy.uz-cyrl.yaml",
        "umumiy.uz-latn.yaml",
    ]
    latin, cyrillic, russian = (
        read_template(Path(f"templates/umumiy.{lang}.yaml"))
        for lang in ("uz-latn", "uz-cyrl", "ru")
    )
    assert latin.university is None
    for other in (cyrillic, russian):
        assert other.university is None and other.source_name == latin.source_name
        for part in ("page", "body", "references", "volume"):
            assert getattr(other.config, part) == getattr(latin.config, part)
        strip = {"names"}
        assert [s.model_dump(exclude=strip) for s in other.config.sections] == [
            s.model_dump(exclude=strip) for s in latin.config.sections
        ]
        missing = missing_fields(other.config, other.lang)
        assert not [name for name in missing if name.startswith("sections.")]
