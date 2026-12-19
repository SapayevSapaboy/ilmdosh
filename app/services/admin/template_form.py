"""The form of a template is built from TemplateConfig, so a new requirement needs no new form.

A form is a dictionary of lists of strings, as a browser sends it. Names are paths:
"page.margins.left_mm", "sections.main.order", "sections.main.names.ru".
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from docengine.template import UNTITLED_SECTIONS, Lang, Section, SectionKey, TemplateConfig

Form = Mapping[str, list[str]]

NUMBER = re.compile(r"\d{1,5}(\.\d{1,3})?")
MAX_TEXT = 300
MAX_NAMES = 20
# Chosen in a list of sections when the list is empty on purpose.
NOTHING = "-"


@dataclass(frozen=True)
class Field:
    path: str
    # "choice", "flag", "number", "text" or "sections"
    kind: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Group:
    path: str
    fields: tuple[Field, ...]


class FormError(Exception):
    """Codes of "problem.*" in locales/admin.json by the path of a field."""

    def __init__(self, problems: dict[str, str]) -> None:
        super().__init__(", ".join(problems))
        self.problems = problems


def _plain(annotation: Any) -> Any:
    """The type without None and without limits."""
    if get_origin(annotation) is Annotated:
        return _plain(get_args(annotation)[0])
    if get_origin(annotation) in (Union, UnionType):
        return _plain(next(a for a in get_args(annotation) if a is not type(None)))
    return annotation


def _is_model(annotation: Any) -> bool:
    return isinstance(annotation, type) and issubclass(annotation, BaseModel)


def _field(path: str, annotation: Any) -> Field:
    if get_origin(annotation) is Literal:
        return Field(path, "choice", get_args(annotation))
    if get_origin(annotation) is list:
        return Field(path, "sections", tuple(SectionKey))
    if annotation is bool:
        return Field(path, "flag", ("yes", "no"))
    if annotation in (int, float):
        return Field(path, "number")
    if issubclass(annotation, StrEnum):
        return Field(path, "choice", tuple(annotation))
    assert annotation is str, path
    return Field(path, "text")


def _fields(model: type[BaseModel], prefix: str) -> Iterator[Field]:
    for name, info in model.model_fields.items():
        annotation = _plain(info.annotation)
        if _is_model(annotation):
            yield from _fields(annotation, f"{prefix}{name}.")
        else:
            yield _field(prefix + name, annotation)


def _groups(model: type[BaseModel], prefix: str = "") -> Iterator[Group]:
    for name, info in model.model_fields.items():
        annotation = _plain(info.annotation)
        if not _is_model(annotation):
            continue  # The sections have their own cards.
        if all(_is_model(_plain(f.annotation)) for f in annotation.model_fields.values()):
            yield from _groups(annotation, f"{prefix}{name}.")
        else:
            yield Group(prefix + name, tuple(_fields(annotation, f"{prefix}{name}.")))


GROUPS = tuple(_groups(TemplateConfig))
# What every section has besides its names.
SECTION_FIELDS = tuple(
    _field(name, _plain(info.annotation))
    for name, info in Section.model_fields.items()
    if name not in ("key", "names")
)


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.3f}".rstrip("0").rstrip(".")
    return str(value)


def _get(config: BaseModel, path: str) -> Any:
    value: Any = config
    for name in path.split("."):
        value = getattr(value, name)
    return value


def to_form(config: TemplateConfig) -> dict[str, list[str]]:
    form: dict[str, list[str]] = {}
    for field in (field for group in GROUPS for field in group.fields):
        value = _get(config, field.path)
        if value is None:
            continue
        if field.kind == "sections":
            # In the order of the boxes of the form: it has no meaning of its own.
            form[field.path] = [key.value for key in SectionKey if key in value] or [NOTHING]
        else:
            form[field.path] = [_text(value)]
    for order, section in enumerate(config.sections or [], 1):
        prefix = f"sections.{section.key}."
        form[prefix + "on"], form[prefix + "order"] = ["yes"], [str(order)]
        for field in SECTION_FIELDS:
            if (value := getattr(section, field.path)) is not None:
                form[prefix + field.path] = [_text(value)]
        for lang, names in section.names.items():
            if names:
                form[f"{prefix}names.{lang}"] = ["\n".join(names)]
    return form


class _Reader:
    def __init__(self, form: Form) -> None:
        self._form = form
        self.problems: dict[str, str] = {}

    def text(self, path: str) -> str:
        return (self._form.get(path) or [""])[0].strip()

    def value(self, path: str, field: Field) -> Any | None:
        text = self.text(path)
        if not text:
            return None
        if field.kind == "flag":
            return text == "yes"
        if field.kind == "number":
            text = text.replace(",", ".")
            if not NUMBER.fullmatch(text):
                self.problems[path] = "number"
                return None
        elif field.kind == "choice" and text not in field.options:
            self.problems[path] = "choice"
        elif len(text) > MAX_TEXT:
            self.problems[path] = "long"
        return text

    def sections(self, path: str) -> list[str] | None:
        chosen = [item for item in self._form.get(path) or [] if item]
        if not chosen:
            return None
        return [item for item in chosen if item != NOTHING]

    def names(self, path: str) -> list[str]:
        lines = [" ".join(line.split()) for line in self.text(path).splitlines()]
        names = [line for line in lines if line]
        if len(names) > MAX_NAMES or any(len(name) > MAX_TEXT for name in names):
            self.problems[path] = "long"
        return names


def from_form(form: Form) -> TemplateConfig:
    """Raises FormError."""
    reader = _Reader(form)
    data: dict[str, Any] = {}
    for field in (field for group in GROUPS for field in group.fields):
        if field.kind == "sections":
            value = reader.sections(field.path)
        else:
            value = reader.value(field.path, field)
        if value is not None:
            *parents, name = field.path.split(".")
            target = data
            for parent in parents:
                target = target.setdefault(parent, {})
            target[name] = value
    sections = [_section(reader, key) for key in SectionKey if reader.text(f"sections.{key}.on")]
    if sections:
        sections.sort(key=lambda pair: pair[0])
        data["sections"] = [section for _, section in sections]
    if reader.problems:
        raise FormError(reader.problems)
    try:
        return TemplateConfig.model_validate(data)
    except ValidationError as exc:
        keys = [section["key"] for section in data.get("sections", [])]
        raise FormError(_problems(exc, keys)) from None


def _section(reader: _Reader, key: SectionKey) -> tuple[float, dict[str, Any]]:
    prefix = f"sections.{key}."
    order = reader.value(prefix + "order", Field("order", "number"))
    section: dict[str, Any] = {"key": key}
    for field in SECTION_FIELDS:
        if (value := reader.value(prefix + field.path, field)) is not None:
            section[field.path] = value
    if key not in UNTITLED_SECTIONS:
        names = {lang: reader.names(f"{prefix}names.{lang}") for lang in Lang}
        section["names"] = {lang: found for lang, found in names.items() if found}
    return float(order) if order else float("inf"), section


def _problems(exc: ValidationError, keys: list[str]) -> dict[str, str]:
    problems = {}
    for error in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = [str(part) for part in error["loc"]]
        if len(loc) > 1 and loc[0] == "sections":
            loc[1] = keys[int(loc[1])]
        if error["type"] != "value_error":
            code = "range" if error["type"].startswith(("greater", "less")) else "value"
        elif loc[-1] in ("numbering", "label"):
            code = "pattern"
        else:
            # The limits of pages are compared with each other.
            loc, code = [*loc, "min_pages"], "pages"
        problems[".".join(loc)] = code
    return problems


@dataclass(frozen=True)
class Change:
    path: str
    old: list[str]
    new: list[str]


def compare(old: TemplateConfig, new: TemplateConfig) -> list[Change]:
    """What differs, in the order of the form."""
    before, after = to_form(old), to_form(new)
    changes = [
        Change(path, before.get(path, []), after.get(path, []))
        for path in _paths()
        if before.get(path) != after.get(path)
    ]
    # Numbers would change for every section that follows a new one.
    orders = [[s.key.value for s in config.sections or []] for config in (old, new)]
    if orders[0] != orders[1]:
        changes.append(Change("sections.order", *orders))
    return changes


def _paths() -> Iterator[str]:
    for group in GROUPS:
        yield from (field.path for field in group.fields)
    for key in SectionKey:
        yield from (f"sections.{key}.{field.path}" for field in SECTION_FIELDS)
        yield from (f"sections.{key}.names.{lang}" for lang in Lang)
