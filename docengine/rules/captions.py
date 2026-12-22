from collections.abc import Iterator

from docengine.document import Paragraph, Table
from docengine.issues import Finding, Severity
from docengine.rules.base import Context
from docengine.structure import Caption, Role, normalize
from docengine.template import Caption as CaptionFormat
from docengine.template import SectionKey

CAPTION_ZONES = (SectionKey.INTRODUCTION, SectionKey.MAIN, SectionKey.CONCLUSION)


class _CaptionRule:
    kind: str
    role: Role

    def check(self, context: Context) -> Iterator[Finding]:
        expected: CaptionFormat = getattr(context.config, f"{self.kind}s")
        if expected == CaptionFormat():
            return
        captions = [
            caption
            for caption in context.structure.captions
            if caption.kind == self.kind and context.structure.zones[caption.index] in CAPTION_ZONES
        ]
        yield from self._without_caption(context, {c.object_index for c in captions})
        fixable = can_renumber(context, captions)
        previous: dict[int | None, int] = {}
        for caption in captions:
            yield from self._format(context, caption, expected, fixable)
            if not caption.continued:
                yield from self._number(context, caption, expected, previous, fixable)

    def _without_caption(self, context: Context, captioned: set[int | None]) -> Iterator[Finding]:
        structure = context.structure
        for block in context.document.blocks:
            index = block.index
            if (
                structure.roles[index] != self.role
                or structure.zones[index] not in CAPTION_ZONES
                or index in captioned
            ):
                continue
            if isinstance(block, Table) and not block.has_figure:
                # A single row or column is used for layout, not for data.
                if len(block.rows) < 2 or max(map(len, block.rows)) < 2:
                    continue
            if self._shares_caption(structure.roles, index, captioned):
                continue
            yield Finding(self.kind, f"{self.kind}.no_caption", block=index)

    def _shares_caption(self, roles: list[Role], index: int, captioned: set[int | None]) -> bool:
        """Several pictures in a row may have one caption."""
        if self.role != Role.FIGURE:
            return False
        for step in (1, -1):
            other = index + step
            while 0 <= other < len(roles) and roles[other] in (Role.EMPTY, Role.FIGURE):
                if other in captioned:
                    return True
                other += step
        return False

    def _format(
        self, context: Context, caption: Caption, expected: CaptionFormat, fixable: bool
    ) -> Iterator[Finding]:
        paragraph = context.document.blocks[caption.index]
        if expected.position and caption.position and caption.object_index != caption.index:
            if caption.position != expected.position:
                params = {"expected": expected.position}
                yield Finding(
                    self.kind, f"{self.kind}.position", block=caption.index, params=params
                )
        if (
            expected.alignment
            and not caption.in_box
            and isinstance(paragraph, Paragraph)
            and paragraph.format.alignment != expected.alignment
        ):
            params = {"expected": expected.alignment, "actual": paragraph.format.alignment}
            yield Finding(
                self.kind,
                f"{self.kind}.alignment",
                block=caption.index,
                params=params,
                auto_fixable=True,
            )
        if expected.label and len(caption.numbers) == (1 if expected.numbering == "global" else 2):
            label = expected.label.format(
                chapter=caption.numbers[0], index=caption.numbers[-1], roman=""
            )
            if compact(caption.prefix) != compact(label):
                yield Finding(
                    self.kind,
                    f"{self.kind}.label",
                    Severity.WARNING,
                    caption.index,
                    {"expected": label},
                    # Another word, such as "Таблица", is the choice of the author.
                    auto_fixable=fixable and same_word(caption.prefix, label),
                )

    def _number(
        self,
        context: Context,
        caption: Caption,
        expected: CaptionFormat,
        previous: dict[int | None, int],
        fixable: bool,
    ) -> Iterator[Finding]:
        if expected.numbering is None:
            return
        chapter = context.structure.chapters[caption.index]
        if expected.numbering == "by_chapter":
            group = chapter or (caption.numbers[0] if len(caption.numbers) > 1 else None)
            if group is None:
                return
            wanted = (group, previous.get(group, 0) + 1)
        else:
            group = None
            wanted = (previous.get(None, 0) + 1,)
        if len(caption.numbers) != len(wanted):
            previous[group] = wanted[-1]
            params = {"expected": expected.numbering}
            yield Finding(
                self.kind,
                f"{self.kind}.numbering",
                block=caption.index,
                params=params,
                auto_fixable=fixable,
            )
            return
        # Continue from the number found, so that one mistake is not reported many times.
        previous[group] = caption.numbers[-1]
        if caption.numbers != wanted:
            params = {
                "expected": ".".join(map(str, wanted)),
                "actual": ".".join(map(str, caption.numbers)),
            }
            yield Finding(
                self.kind,
                f"{self.kind}.number",
                block=caption.index,
                params=params,
                auto_fixable=fixable,
            )


class TableCaptionRule(_CaptionRule):
    kind = "table"
    role = Role.TABLE


class FigureCaptionRule(_CaptionRule):
    kind = "figure"
    role = Role.FIGURE


def can_renumber(context: Context, captions: list[Caption]) -> bool:
    """Numbers made by a Word list are not in the text, so they cannot be replaced there.

    Nor are those in text boxes.
    """
    return not any(
        context.document.blocks[caption.index].label or caption.in_box for caption in captions
    )


def same_word(prefix: str, label: str) -> bool:
    first, second = ("".join(c for c in normalize(t) if c.isalpha()) for t in (prefix, label))
    return first == second


def compact(text: str) -> str:
    return normalize(text).replace(" ", "").replace("–", "-").replace("—", "-").strip(".-")
