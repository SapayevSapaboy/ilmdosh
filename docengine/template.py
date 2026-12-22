"""Formatting requirements of a university. Every field is optional: None is not checked."""

from collections.abc import Iterator
from enum import StrEnum
from string import Formatter
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


class Lang(StrEnum):
    UZ_LATN = "uz-latn"
    UZ_CYRL = "uz-cyrl"
    RU = "ru"
    KAA = "kaa"
    EN = "en"


class SectionKey(StrEnum):
    TITLE = "title"
    ANNOTATION = "annotation"
    CONTENTS = "contents"
    ABBREVIATIONS = "abbreviations"
    INTRODUCTION = "introduction"
    MAIN = "main"
    CONCLUSION = "conclusion"
    REFERENCES = "references"
    APPENDICES = "appendices"


# These have no heading of their own, so they need no names.
UNTITLED_SECTIONS = {SectionKey.TITLE, SectionKey.MAIN}

PATTERN_FIELDS = {"roman", "chapter", "index"}


def _check_pattern(pattern: str) -> str:
    fields = {name for _, name, _, _ in Formatter().parse(pattern) if name is not None}
    if not fields or not fields <= PATTERN_FIELDS:
        raise ValueError(f"pattern must use only {sorted(PATTERN_FIELDS)} in braces")
    return pattern


NumberPattern = Annotated[str, AfterValidator(_check_pattern)]
Positive = Annotated[float, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0)]
Count = Annotated[int, Field(ge=1)]
Alignment = Literal["left", "center", "right", "justify"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _PageRange(_Model):
    min_pages: Count | None = None
    max_pages: Count | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min_pages and self.max_pages and self.min_pages > self.max_pages:
            raise ValueError("min_pages is greater than max_pages")
        return self


class Margins(_Model):
    top_mm: NonNegative | None = None
    bottom_mm: NonNegative | None = None
    left_mm: NonNegative | None = None
    right_mm: NonNegative | None = None


class Page(_Model):
    size: Literal["A4"] | None = None
    margins: Margins = Margins()
    number_position: (
        Literal[
            "top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"
        ]
        | None
    ) = None
    # The first section that shows a page number, and the number shown there.
    number_from_section: SectionKey | None = None
    number_from_value: Count | None = None


class Body(_Model):
    font: str | None = None
    size_pt: Positive | None = None
    line_spacing: Positive | None = None
    first_line_indent_mm: NonNegative | None = None
    alignment: Alignment | None = None


class Heading(_Model):
    font: str | None = None
    size_pt: Positive | None = None
    bold: bool | None = None
    uppercase: bool | None = None
    numbering: NumberPattern | None = None
    new_page: bool | None = None
    space_before_pt: NonNegative | None = None
    space_after_pt: NonNegative | None = None


class Headings(_Model):
    """level1 is a chapter, level2 a paragraph, level3 a sub-paragraph."""

    level1: Heading = Heading()
    level2: Heading = Heading()
    level3: Heading = Heading()


class Section(_PageRange):
    key: SectionKey
    required: bool = True
    uppercase: bool | None = None
    new_page: bool | None = None
    names: dict[Lang, list[str]] = Field(default_factory=dict)


class Caption(_Model):
    label: NumberPattern | None = None
    position: Literal["above", "below"] | None = None
    alignment: Alignment | None = None
    numbering: Literal["global", "by_chapter"] | None = None


class References(_Model):
    style: str | None = None
    # "grouped": by source type, alphabetically inside each group.
    order: Literal["alphabetical", "citation", "grouped"] | None = None
    citation: Literal["brackets", "footnote"] | None = None
    # Of the list itself.
    font: str | None = None
    size_pt: Positive | None = None
    footnote_font: str | None = None
    footnote_size_pt: Positive | None = None
    min_count: Count | None = None


class Volume(_PageRange):
    min_chapters: Count | None = None
    # Sections that do not count towards the page limits.
    excluded_sections: list[SectionKey] | None = None


class TemplateConfig(_Model):
    page: Page = Page()
    body: Body = Body()
    headings: Headings = Headings()
    # The list order is the required order in the document.
    sections: list[Section] | None = None
    tables: Caption = Caption()
    figures: Caption = Caption()
    references: References = References()
    volume: Volume = Volume()

    @model_validator(mode="after")
    def _unique_sections(self) -> Self:
        keys = [section.key for section in self.sections or []]
        if len(keys) != len(set(keys)):
            raise ValueError("sections contain a duplicate key")
        return self

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def merge_templates(*configs: TemplateConfig) -> TemplateConfig:
    """Merge configs given from the most general to the most specific.

    A later value wins; an empty one keeps the earlier value. Lists are replaced whole.
    """
    merged: dict[str, Any] = {}
    for config in configs:
        _merge_into(merged, config.to_json())
    return TemplateConfig.model_validate(merged)


def _merge_into(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_into(target[key], value)
        else:
            target[key] = value


def missing_fields(config: TemplateConfig, lang: Lang) -> list[str]:
    """List the empty fields, which will not be checked."""
    missing = list(_empty_paths(config, ""))
    for section in config.sections or []:
        if section.key not in UNTITLED_SECTIONS and not section.names.get(lang):
            missing.append(f"sections.{section.key}.names.{lang}")
    return missing


def unchecked(config: TemplateConfig) -> list[str]:
    """What the program does not look at, so that "no problems" is not read as "all is right"."""
    found = ["content", "title_page", "formulas"]
    if config.body.first_line_indent_mm is None:
        found.append("indent")
    if config.body.alignment is None:
        found.append("alignment")
    if config.references.order == "grouped":
        found.append("reference_groups")
    keys = {section.key for section in config.sections or []}
    if SectionKey.ANNOTATION in keys:
        found.append("annotation_languages")
    if SectionKey.APPENDICES in keys:
        found.append("appendix_volume")
    return found


def _empty_paths(model: BaseModel, prefix: str) -> Iterator[str]:
    for name in type(model).model_fields:
        value = getattr(model, name)
        if value is None:
            yield prefix + name
        elif isinstance(value, BaseModel):
            yield from _empty_paths(value, f"{prefix}{name}.")
