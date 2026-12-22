"""The second layer of the boundary: no answer of the AI may carry a ready text of a thesis.

The first layer is the instruction in prompts.py. This one does not trust the model at all:
every string must look like what its field is for, and together they must not read as a text.
"""

import re
from collections.abc import Iterable

from app.services.plans.answers import Guide, QuestionList, Review, VariantList
from app.services.plans.outline import (
    CHAPTERS,
    MAX_TITLE,
    PARAGRAPHS,
    Outline,
    paragraph_numbers,
)

QUESTIONS = range(5, 8)
VARIANTS = 3
GUIDE_QUESTIONS = range(2, 7)
GUIDE_EVIDENCE = range(1, 6)
GUIDE_QUERIES = range(1, 5)

TITLE_WORDS = 25
QUESTION_WORDS = 45
EVIDENCE_WORDS = 25
COMMENT_WORDS = 40
DIFFERENCE_WORDS = 35
QUERY_WORDS = 10
# A phrase of this many words in quotes is a ready wording, not a comment.
QUOTED_WORDS = 7
# Shorter phrases are ordinary names even with a full stop, or with a verb at the end.
DOTTED_WORDS = 9
VERB_WORDS = 4


class UnsafeAnswer(Exception):
    """The answer must not be shown. The code says which rule it breaks."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_SENTENCE_END = re.compile(r"[.!?…]+[»”\"')\]]*\s+(?=[«“\"'(\[]?[^\W\d_])")
# Abbreviations that end with a dot in the middle of a sentence.
_SHORT = re.compile(
    r"\b(?:masalan|jum|va\s+b|va\s+h\.?\s*k|h\.?\s*k|sh\.?\s*k|b|y|yy|т|д|п|др|пр|г|гг|см|напр|и\s+т"
    r"|e\.?g|i\.?e|etc|vs|al|[^\W\d_])\.",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"[«“\"]([^«»“”\"]+)[»”\"]")
_FINITE_END = re.compile(
    r"(?:[aiy]di|[aiy]dilar|dir|moqda|lozim|kerak|mumkin|zarur|edi|emas|gan|"
    r"[аийяе]ди|[аийя]дилар|дир|моқда|лозим|керак|мумкин|зарур|эди|эмас|ган)[.;!…]*$",
    re.IGNORECASE,
)
_FINITE_WORD = re.compile(
    r"\b(?:is|are|was|were|has|have|shows?|plays?|becomes?|"
    r"является|являются|представляет|имеет|имеют|играет|играют|рассматрива(?:ет|ют)ся|"
    r"позволяет|позволяют|становится|показывает|показывают|определяется|обусловлена?|"
    r"hisoblanadi|ҳисобланади)\b",
    re.IGNORECASE,
)

_ASKING = re.compile(
    r"\b(?:qaysi|qanday|qanaqa|nima|nega|nechuk|kim|qachon|qayer|qaer|necha|nechta|nechanchi|qancha|"
    r"қайси|қандай|қанақа|нима|нега|ким|қачон|қаер|неча|нечта|нечанчи|қанча|"
    r"как|какой|какая|какое|какие|каких|каким|какую|какова|каковы|что|чем|чего|чему|кто|кого|кем|"
    r"где|когда|почему|зачем|откуда|куда|сколько|чей|насколько|ли|"
    r"what|which|who|whom|whose|when|where|why|how)|"
    r"\w(?:mi|ми|chi|чи|mikan|микан|misiz|мисиз|mikin|микин)\b|"
    r"^\W*(?:is|are|was|were|do|does|did|can|could|will|would|has|have|should)\b",
    re.IGNORECASE,
)


def words(text: str) -> int:
    return len(re.findall(r"\w[\w'’‘ʻʼ`-]*", text))


def sentences(text: str) -> int:
    text = _SHORT.sub(" ", text.strip())
    return len(_SENTENCE_END.findall(text)) + 1


def is_statement(text: str) -> bool:
    """A full sentence that tells something, as a text of a thesis does."""
    text = text.strip()
    if text.endswith("?"):
        return False
    if words(text) >= VERB_WORDS and (_FINITE_END.search(text) or _FINITE_WORD.search(text)):
        return True
    return words(text) >= DOTTED_WORDS and _SHORT.sub(" ", text).rstrip().endswith(".")


def _line(text: str, limit: int, code: str, max_sentences: int = 1) -> None:
    if not text.strip() or "\n" in text.strip():
        raise UnsafeAnswer(f"{code}_shape")
    if words(text) > limit or sentences(text) > max_sentences:
        raise UnsafeAnswer(f"{code}_text")


def _questions(items: list[str], count: range, code: str) -> None:
    if len(items) not in count:
        raise UnsafeAnswer(f"{code}_count")
    for item in items:
        _line(item, QUESTION_WORDS, code)
        if not item.strip().endswith("?"):
            raise UnsafeAnswer(f"{code}_statement")
    # A statement does not become a question by its last sign.
    if sum(not _ASKING.search(item) for item in items) > 1:
        raise UnsafeAnswer(f"{code}_statement")


def _labels(items: Iterable[str], limit: int, code: str) -> None:
    """Names of things, not sentences: an essay cut into a list is found here."""
    items = list(items)
    for item in items:
        _line(item, limit, code)
    if sum(is_statement(item) for item in items) > len(items) // 20:
        raise UnsafeAnswer(f"{code}_statement")


def _comment(text: str, known: str, code: str) -> None:
    _line(text, COMMENT_WORDS, code, max_sentences=2)
    for quoted in _QUOTED.findall(text):
        # The words of the student may be quoted back, new ones may not be dictated.
        if words(quoted) >= QUOTED_WORDS and _plain(quoted) not in known:
            raise UnsafeAnswer(f"{code}_dictated")


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def check_questions(answer: QuestionList) -> None:
    _questions(answer.questions, QUESTIONS, "question")


def check_variants(answer: VariantList) -> None:
    if len(answer.variants) != VARIANTS:
        raise UnsafeAnswer("variant_count")
    for variant in answer.variants:
        _line(variant.difference, DIFFERENCE_WORDS, "difference")
        if len(variant.chapters) not in CHAPTERS:
            raise UnsafeAnswer("chapter_count")
        titles = []
        for chapter in variant.chapters:
            if len(chapter.paragraphs) not in PARAGRAPHS:
                raise UnsafeAnswer("paragraph_count")
            titles += [chapter.title, *chapter.paragraphs]
        _labels(titles, TITLE_WORDS, "title")
        if any(len(title) > MAX_TITLE for title in titles):
            raise UnsafeAnswer("title_text")


def check_review(answer: Review, outline: Outline, goal: str, tasks: list[str]) -> None:
    known = _plain(
        " ".join([goal, *tasks, *(t for c in outline for t in (c.title, *c.paragraphs))])
    )
    if [task.number for task in answer.tasks] != list(range(1, len(tasks) + 1)):
        raise UnsafeAnswer("task_count")
    numbers = set(paragraph_numbers(outline))
    _comment(answer.goal_comment, known, "goal")
    for task in answer.tasks:
        if not set(task.paragraphs) <= numbers:
            raise UnsafeAnswer("task_paragraph")
        _comment(task.comment, known, "task")


def check_guide(answer: Guide, outline: Outline) -> None:
    if [p.number for p in answer.paragraphs] != paragraph_numbers(outline):
        raise UnsafeAnswer("guide_count")
    evidence = []
    for paragraph in answer.paragraphs:
        _questions(paragraph.questions, GUIDE_QUESTIONS, "guide_question")
        if len(paragraph.evidence) not in GUIDE_EVIDENCE:
            raise UnsafeAnswer("evidence_count")
        evidence += paragraph.evidence
        if len(paragraph.search_queries) not in GUIDE_QUERIES:
            raise UnsafeAnswer("query_count")
        for query in paragraph.search_queries:
            _line(query, QUERY_WORDS, "query")
    _labels(evidence, EVIDENCE_WORDS, "evidence")
