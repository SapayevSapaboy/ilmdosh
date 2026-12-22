"""Messages of the plan assistant. Titles and sources are in the language of the work."""

from app.bot.messages import MAX_LENGTH
from app.i18n import translate
from app.models.enums import PlanStep
from app.services.plans.document import guide_lists, labels
from app.services.plans.outline import Outline, outline_text
from app.services.plans.service import PlanView

TOPIC_SHOWN = 200


def split(text: str) -> list[str]:
    """Parts that Telegram accepts, cut between lines."""
    parts = []
    while len(text) > MAX_LENGTH:
        end = text.rfind("\n", 1, MAX_LENGTH)
        end = end if end > 0 else MAX_LENGTH
        parts.append(text[:end].rstrip())
        text = text[end:].lstrip("\n")
    return [*parts, text]


def short(text: str, length: int = TOPIC_SHOWN) -> str:
    return text if len(text) <= length else text[: length - 1] + "…"


def question_text(plan: PlanView, index: int, lang: str) -> str:
    return translate("bot.plan_question", lang).format(
        number=index + 1, total=len(plan.questions), question=plan.questions[index]
    )


def answers_text(plan: PlanView, lang: str) -> str:
    """What the student has answered so far, to be corrected."""
    blocks = [translate("bot.plan_answers", lang)]
    for index, question in enumerate(plan.questions):
        if (answer := plan.answers.get(str(index))) is not None:
            blocks.append(f"{index + 1}. {question}\n— {answer or skipped(lang)}")
    return "\n\n".join(blocks)


def change_text(plan: PlanView, index: int, lang: str) -> str:
    text = translate("bot.plan_change", lang).format(
        question=plan.questions[index], answer=plan.answers[str(index)] or skipped(lang)
    )
    if plan.step == PlanStep.VARIANTS:
        text += "\n\n" + translate("bot.plan_change_variants", lang)
    return text


def skipped(lang: str) -> str:
    return translate("bot.plan_skipped", lang)


def variant_text(plan: PlanView, index: int, lang: str) -> str:
    variant = plan.variants.variants[index]
    header = translate("bot.plan_variant", lang).format(number=index + 1)
    return f"{header}\n{variant.difference}\n\n{outline(variant.chapters, plan.lang)}"


def outline(chapters: Outline, work_lang: str) -> str:
    return outline_text(chapters, labels(work_lang)["chapter_word"])


def review_text(plan: PlanView, lang: str) -> str:
    """What the assistant thinks about the goal and the tasks of the student."""

    def mark(fits: bool) -> str:
        return "✅" if fits else "⚠️"

    review = plan.review
    goal = translate("bot.plan_review_goal", lang)
    blocks = [
        translate("bot.plan_review", lang),
        f"{mark(review.goal_fits)} {goal}\n{review.goal_comment}",
    ]
    for task in review.tasks:
        # A task without a paragraph has nowhere to be solved, whatever the AI says.
        fits = task.fits and bool(task.paragraphs)
        places = ", ".join(task.paragraphs) or translate("bot.plan_no_paragraph", lang)
        title = translate("bot.plan_review_task", lang).format(number=task.number, places=places)
        blocks.append(f"{mark(fits)} {title}\n{task.comment}")
    blocks.append(translate("bot.plan_review_note", lang))
    return "\n\n".join(blocks)


def paragraph_text(plan: PlanView, number: str) -> str:
    chapter, index = (int(part) for part in number.split("."))
    blocks = [f"{number}. {plan.outline[chapter - 1].paragraphs[index - 1]}"]
    for name, items in guide_lists(plan, number):
        blocks.append("\n".join([name, *(f"• {item}" for item in items)]))
    return "\n\n".join(blocks)


def ready_text(plan: PlanView, lang: str) -> str:
    """The finished plan: which paragraphs have no sources."""
    empty = [number for number, sources in plan.sources.items() if not sources]
    missed = [guide.number for guide in plan.guide if guide.number not in plan.sources]
    lines = [translate("bot.plan_ready", lang)]
    if empty:
        lines.append(translate("bot.plan_no_sources", lang).format(numbers=", ".join(empty)))
    if missed:
        lines.append(translate("bot.plan_not_searched", lang).format(numbers=", ".join(missed)))
    lines.append(translate("bot.plan_open_paragraph", lang))
    return "\n\n".join(lines)


def plans_text(plans: list[PlanView], lang: str) -> str:
    lines = [translate("bot.plans", lang)]
    for number, plan in enumerate(plans, 1):
        state = "ready" if plan.step == PlanStep.READY else "unfinished"
        lines.append(f"{number}. {short(plan.topic)}\n{translate(f'bot.plan_{state}_state', lang)}")
    return "\n\n".join(lines)
