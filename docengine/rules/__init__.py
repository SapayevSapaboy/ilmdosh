from docengine.rules.base import Context, PageMap, Rule
from docengine.rules.captions import FigureCaptionRule, TableCaptionRule
from docengine.rules.composition import SectionRule, TocRule, VolumeRule
from docengine.rules.layout import BodyTextRule, HeadingRule, PageRule
from docengine.rules.references import ReferenceRule

RULES: tuple[Rule, ...] = (
    SectionRule(),
    TocRule(),
    VolumeRule(),
    PageRule(),
    BodyTextRule(),
    HeadingRule(),
    TableCaptionRule(),
    FigureCaptionRule(),
    ReferenceRule(),
)

__all__ = [
    "RULES",
    "BodyTextRule",
    "Context",
    "FigureCaptionRule",
    "HeadingRule",
    "PageMap",
    "PageRule",
    "ReferenceRule",
    "Rule",
    "SectionRule",
    "TableCaptionRule",
    "TocRule",
    "VolumeRule",
]
