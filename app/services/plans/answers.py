"""Shapes of the answers of the AI. There is no field where a text of a thesis would belong."""

from pydantic import BaseModel, ConfigDict


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The student has asked to write a text of the thesis.
    writing_request: bool


class QuestionList(Answer):
    questions: list[str]


class OutlineChapter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    paragraphs: list[str]


class Variant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # One sentence: how it differs from the other two.
    difference: str
    chapters: list[OutlineChapter]


class VariantList(Answer):
    variants: list[Variant]


class TaskReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: int
    # Numbers of the paragraphs where the task is solved, such as "2.1".
    paragraphs: list[str]
    fits: bool
    comment: str


class Review(Answer):
    """Whether the goal and the tasks of the student fit the topic and the plan."""

    goal_fits: bool
    goal_comment: str
    tasks: list[TaskReview]


class ParagraphGuide(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: str
    questions: list[str]
    evidence: list[str]
    # Keywords: two in English, narrow and broad, then in Russian and in Uzbek.
    # Older plans have only the English ones.
    search_queries: list[str]


class Guide(Answer):
    paragraphs: list[ParagraphGuide]
