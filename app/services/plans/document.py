"""The finished plan as a DOCX in the language of the work."""

import json
from functools import lru_cache

from app.i18n import LOCALES_DIR
from app.services.plans.outline import chapter_label
from app.services.plans.service import PlanView
from app.services.plans.sources import Found
from docengine.numbering import to_roman
from docengine.plan_document import PlanChapter, PlanContent, PlanParagraph, build_plan
from docengine.template import Lang, SectionKey, TemplateConfig


@lru_cache
def _all_labels() -> dict[str, dict[str, str]]:
    return json.loads((LOCALES_DIR / "plan.json").read_text(encoding="utf-8"))


def labels(lang: str) -> dict[str, str]:
    return _all_labels()[lang]


def source_line(source: Found) -> str:
    place = ", ".join(str(part) for part in (source.journal, source.year) if part)
    parts = [part.rstrip(".") for part in (source.authors, source.title, place) if part]
    return f"{'. '.join(parts)}. {source.url}"


def guide_lists(plan: PlanView, number: str) -> list[tuple[str, list[str]]]:
    """Questions, evidence and sources of a paragraph with their labels."""
    text = labels(plan.lang)
    guide = next((guide for guide in plan.guide if guide.number == number), None)
    if guide is None:
        return []
    if number in plan.sources:
        sources = [source_line(s) for s in plan.sources[number]] or [text["no_sources"]]
    else:
        sources = [text["not_searched"]]
    return [
        (text["questions"], guide.questions),
        (text["evidence"], guide.evidence),
        (text["sources"], sources),
    ]


def plan_file(plan: PlanView, config: TemplateConfig) -> bytes:
    return build_plan(_content(plan, config), config)


def _content(plan: PlanView, config: TemplateConfig) -> PlanContent:
    text = labels(plan.lang)
    chapters = []
    for number, chapter in enumerate(plan.outline, 1):
        paragraphs = [
            PlanParagraph(f"{number}.{index}. {title}", guide_lists(plan, f"{number}.{index}"))
            for index, title in enumerate(chapter.paragraphs, 1)
        ]
        label = _chapter_label(number, config, text["chapter_word"])
        chapters.append(PlanChapter(f"{label}. {chapter.title}", paragraphs))
    return PlanContent(
        title=text["title"],
        topic=plan.topic,
        details=[(text["direction"], plan.direction)],
        plan_title=text["plan"],
        before=[_section(config, SectionKey.INTRODUCTION, plan.lang, text["introduction"])],
        after=[
            _section(config, SectionKey.CONCLUSION, plan.lang, text["conclusion"]),
            _section(config, SectionKey.REFERENCES, plan.lang, text["references"]),
        ],
        goal=(text["goal"], plan.goal or ""),
        tasks=(text["tasks"], plan.tasks),
        chapters=chapters,
        notes=[text["note_help"], text["note_sources"]],
    )


def _chapter_label(number: int, config: TemplateConfig, word: str) -> str:
    pattern = config.headings.level1.numbering
    if pattern:
        return pattern.format(roman=to_roman(number), chapter=number, index=number)
    return chapter_label(number, word)


def _section(config: TemplateConfig, key: SectionKey, lang: str, default: str) -> str:
    """The name that the university requires, or the usual one."""
    section = next((s for s in config.sections or [] if s.key == key), None)
    names = section.names.get(Lang(lang)) if section else None
    return names[0] if names else default
