"""Requirements edited in the panel: the form, versions, trials, approval, requests of students."""

import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.api.admin import labels
from app.load_template import read_template
from app.models.enums import AdminRole, CheckStatus
from app.repositories.templates import TemplateRepository
from app.services.admin.template_form import (
    GROUPS,
    SECTION_FIELDS,
    FormError,
    compare,
    from_form,
    to_form,
)
from app.services.processing import EngineResult
from app.services.templates import TemplateService
from app.services.trials import KEEP_TIME
from docengine.template import Lang, SectionKey, TemplateConfig
from tests.fakes import docx
from tests.panel import panel, plain

TEMPLATES = sorted((Path(__file__).parent.parent / "templates").glob("*.yaml"))


class FormReader(HTMLParser):
    """What a browser would send if nothing were changed."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.values: dict[str, list[str]] = {}
        self._select = self._textarea = None
        self._first, self._chosen, self._text = None, None, ""
        self.feed(page)

    def _add(self, name: str, value: str) -> None:
        self.values.setdefault(name, []).append(value)

    def handle_starttag(self, tag, attributes):
        a = dict(attributes)
        if tag == "input" and a.get("name"):
            if a.get("type") != "checkbox" or "checked" in a:
                self._add(a["name"], a.get("value") or "")
        elif tag == "select":
            self._select, self._first, self._chosen = a["name"], None, None
        elif tag == "option" and self._select:
            value = a.get("value") or ""
            self._first = value if self._first is None else self._first
            self._chosen = value if "selected" in a else self._chosen
        elif tag == "textarea":
            self._textarea, self._text = a["name"], ""

    def handle_data(self, data):
        if self._textarea:
            self._text += data

    def handle_endtag(self, tag):
        if tag == "select":
            self._add(self._select, self._first if self._chosen is None else self._chosen)
            self._select = None
        elif tag == "textarea":
            self._add(self._textarea, self._text)
            self._textarea = None


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.stem)
def test_form_keeps_every_requirement(path):
    config = read_template(path).config
    read = from_form(to_form(config))
    assert to_form(read) == to_form(config) and not compare(read, config)


def test_form_keeps_unusual_values():
    config = TemplateConfig.model_validate(
        {
            "body": {"size_pt": 13.5, "line_spacing": 1.15},
            "headings": {"level2": {"bold": False, "numbering": "{chapter}.{index}."}},
            "sections": [
                {"key": "main", "min_pages": 60},
                {"key": "annotation", "required": False, "names": {"ru": ["Аннотация", "Реферат"]}},
            ],
            "volume": {"excluded_sections": []},
        }
    )
    assert from_form(to_form(config)) == config
    assert from_form({}) == TemplateConfig()


def test_every_field_has_a_name():
    """A new field of TemplateConfig needs a line in locales/admin.json, and nothing else."""
    fields = [field for group in GROUPS for field in group.fields]
    assert len(fields) > 40
    for field in fields:
        assert labels.find(f"field.{field.path}", f"field.{field.path.rsplit('.', 1)[-1]}")
        for value in field.options:
            assert value == "A4" or labels.option(str(value)) != value, (field.path, value)
    for field in SECTION_FIELDS:
        assert labels.find(f"field.{field.path}"), field.path


@pytest.mark.parametrize(
    ("values", "problems"),
    [
        ({"body.size_pt": "o'n to'rt"}, {"body.size_pt": "number"}),
        ({"body.size_pt": "0"}, {"body.size_pt": "range"}),
        ({"body.size_pt": "-3"}, {"body.size_pt": "number"}),
        ({"page.number_from_value": "1.5"}, {"page.number_from_value": "value"}),
        ({"page.size": "A9"}, {"page.size": "choice"}),
        ({"body.font": "x" * 301}, {"body.font": "long"}),
        ({"tables.label": "jadval"}, {"tables.label": "pattern"}),
        ({"volume.min_pages": "90", "volume.max_pages": "60"}, {"volume.min_pages": "pages"}),
        (
            {
                "sections.main.on": "yes",
                "sections.main.min_pages": "9",
                "sections.main.max_pages": "6",
            },
            {"sections.main.min_pages": "pages"},
        ),
    ],
)
def test_wrong_values_are_explained(values, problems):
    with pytest.raises(FormError) as caught:
        from_form({name: [value] for name, value in values.items()})
    assert caught.value.problems == problems
    for path, code in problems.items():
        assert labels.path_label(path) and labels.find(f"problem.{code}")


def test_differences_are_readable():
    def config(*keys, **body):
        return TemplateConfig.model_validate({"body": body, "sections": [{"key": k} for k in keys]})

    old = config("title", "main", size_pt=14, alignment="left")
    new = config("title", "introduction", "main", size_pt=12, alignment="left")
    found = {
        labels.path_label(c.path): (labels.change_text(c, c.old), labels.change_text(c, c.new))
        for c in compare(old, new)
    }
    assert found["Asosiy matn: Shrift o'lchami, pt"] == ("14", "12")
    assert found["Kirish: Majburiy"] == ("—", "ha")
    order = "Titul varag'i, Asosiy qism", "Titul varag'i, Kirish, Asosiy qism"
    assert found["Bo'limlar tartibi"] == order
    assert len(found) == 3 and not compare(new, new)


async def edit(person, template_id, **changes):
    """Open the form, change some fields and send everything as a browser does."""
    page = await person.get(f"/templates/{template_id}/edit")
    assert page.status_code == 200
    values = FormReader(page.text).values
    values |= {name.replace("__", "."): value for name, value in changes.items()}
    return await person.post(f"/templates/{template_id}/edit", **values)


def number_in(response) -> int:
    return int(re.search(r"/templates/(\d+)", str(response.url))[1])


async def test_new_university_without_a_programmer(database):
    """From the request of a student to the check by the new requirements."""
    async with panel(database) as p:
        w, operator = p.w, await p.entered("op", AdminRole.OPERATOR)
        student = await w.users.get(7, "uz")
        await w.users.request_template(student.id, "Yangi universitet", b"%PDF talab", ".pdf")

        page = await operator.get("/requests")
        assert "Yangi universitet" in page.text
        page = await operator.get("/requests/1")
        link = re.search(r'href="/admin(/templates/new\?[^"]+)"', page.text)[1]
        assert (await operator.post("/requests/1/document")).content == b"%PDF talab"
        await operator.post("/requests/1/start")
        page = await operator.get(link)
        assert FormReader(page.text).values["name"] == ["Yangi universitet"]

        page = await operator.post(
            "/templates/new",
            name="Yangi universitet",
            type="state",
            region="Buxoro",
            lang="uz-latn",
        )
        template_id = number_in(page)
        page = await edit(
            operator,
            template_id,
            source_name="1-son buyruq",
            source_date="2025-09-01",
            page__margins__left_mm="30",
            body__size_pt="14",
            body__line_spacing="1,5",
            sections__main__on="yes",
            sections__main__min_pages="60",
        )
        assert "Saqlandi" in plain(page)

        sample = {"file": ("namuna.docx", b"PK sample")}
        page = await operator.post(f"/templates/{template_id}/trials", files=sample)
        assert "navbatda" in plain(page) and "hx-trigger" in page.text
        await p.trials.process(w.queue.trials[-1])
        job = w.engine.jobs[-1]
        assert (job.data, job.config.body.line_spacing) == (b"PK sample", 1.5)
        assert job.config.sections[0].min_pages == 60

        # The student is not told before an administrator approves it.
        answer = await operator.post("/requests/1/finish", university_id="1", sure="yes")
        assert "ishlaydigan shabloni yo'q" in plain(answer)
        boss = await p.entered()
        state = FormReader((await boss.get(f"/templates/{template_id}")).text).values["state"]
        page = await boss.post(f"/templates/{template_id}/approve", state=state, sure="yes")
        assert "tasdiqlandi" in plain(page)

        (found,) = await w.catalog.search("yangi")
        choice = await w.catalog.choose(found.id, None, Lang.UZ_LATN)
        assert choice.template_id == template_id and choice.source.approved
        check_id = await w.checks.submit(student.id, template_id, 5, b"work")
        await w.processor.process(check_id)
        assert w.engine.jobs[-1].config.page.margins.left_mm == 30

        # The student is told at once, so the box must be ticked.
        answer = await operator.post("/requests/1/finish", university_id="1")
        assert answer.status_code == 409 and await w.notices.unsent(with_admin=False) == []
        page = await operator.post("/requests/1/finish", university_id="1", sure="yes")
        assert "So'rov yopildi" in plain(page)
        (notice_id,) = await w.notices.unsent(with_admin=False)
        view = await w.notices.view(notice_id)
        assert (view.kind, view.university) == ("request_done", "Yangi universitet")
        assert (await operator.post("/requests/1/reject", sure="yes")).status_code == 200
        assert len(await w.notices.unsent(with_admin=False)) == 1  # Closed only once.
        assert [a for a in await p.actions() if not a.startswith("admin.")] == [
            "request.document_opened",
            "request.started",
            "university.created",
            "template.created",
            "template.saved",
            "template.approved",
            "request.done",
        ]


async def test_unchanged_form_changes_nothing(database):
    async with panel(database) as p:
        boss = await p.entered()
        for path in TEMPLATES:
            data = read_template(path).model_dump(mode="json")
            data["config"] = read_template(path).config.to_json()
            name = (data.pop("university") or {}).get("name")
            await p.w.add_template(name, approve=False, **data)
        query = "SELECT id, version, config, source_name, source_date FROM templates ORDER BY id"
        before = await p.rows(query)
        for row in before:
            assert "Saqlandi" in plain(await edit(boss, row[0]))
        for old, new in zip(before, await p.rows(query), strict=True):
            configs = [TemplateConfig.model_validate(row[2]) for row in (old, new)]
            assert compare(*configs) == []
            assert new == old
        assert "template.saved" not in await p.actions()


async def test_versions_and_differences(database):
    async with panel(database) as p:
        boss = await p.entered()
        first = await p.w.add_template("Birinchi", config={"body": {"size_pt": 14}})
        page = await edit(boss, first, body__size_pt="12")
        second = number_in(page)
        assert second != first
        words = plain(page)
        assert "2-versiya qoralama" in words
        assert "Asosiy matn: Shrift o'lchami, pt 14 12" in words
        # Students are still checked against the approved one.
        choice = await p.w.catalog.choose(1, None, Lang.UZ_LATN)
        assert choice.template_id == first
        assert (
            (await boss.get(f"/templates/{first}/edit"))
            .headers["location"]
            .endswith(f"/templates/{second}/edit")
        )
        state = FormReader((await boss.get(f"/templates/{second}")).text).values["state"]
        await boss.post(f"/templates/{second}/approve", state=state, sure="yes")
        rows = await p.rows("SELECT id, status FROM templates ORDER BY id")
        assert rows == [(first, "archived"), (second, "approved")]


async def test_two_people_do_not_overwrite_each_other(database):
    async with panel(database) as p:
        boss = await p.entered()
        draft = await p.w.add_template("Birinchi", approve=False)
        values = FormReader((await boss.get(f"/templates/{draft}/edit")).text).values
        seen = FormReader((await boss.get(f"/templates/{draft}")).text).values["state"]
        await edit(boss, draft, body__size_pt="14")
        answer = await boss.post(f"/templates/{draft}/edit", **values | {"body.size_pt": "12"})
        assert answer.status_code == 409 and "o'zgargan" in plain(answer)
        # Nor is something approved that has not been seen.
        answer = await boss.post(f"/templates/{draft}/approve", state=seen, sure="yes")
        assert "o'zgargan" in plain(answer)
        rows = await p.rows("SELECT status, config->'body'->>'size_pt' FROM templates")
        assert rows == [("draft", "14.0")]


async def test_wrong_form_keeps_what_was_typed(database):
    async with panel(database) as p:
        boss = await p.entered()
        draft = await p.w.add_template("Birinchi", approve=False)
        answer = await edit(
            boss, draft, body__size_pt="katta", body__font="Arial", source_date="2025-99-01"
        )
        assert answer.status_code == 422
        values = FormReader(answer.text).values
        assert (values["body.size_pt"], values["body.font"]) == (["katta"], ["Arial"])
        assert "2 ta maydonni tuzating" in plain(answer)


async def test_approval_is_protected(database):
    async with panel(database) as p:
        boss = await p.entered()
        no_source = await p.w.add_template("Birinchi", approve=False, source_date=None)
        common = await p.w.add_template(None, approve=False)
        page = await boss.get(f"/templates/{common}")
        assert "state" in FormReader(page.text).values and "umumiy talab" in plain(page)
        template = await p.w.add_template("Ikkinchi", approve=False)
        form = FormReader((await boss.get(f"/templates/{no_source}/edit")).text).values
        answer = await boss.post(f"/templates/{no_source}/approve", state=form["state"], sure="yes")
        assert "sanasini" in plain(answer)
        assert (await boss.post(f"/templates/{template}/approve")).status_code == 409
        assert {row[0] for row in await p.rows("SELECT status FROM templates")} == {"draft"}
        # The common requirement is approved like any other.
        form = FormReader((await boss.get(f"/templates/{common}/edit")).text).values
        await boss.post(f"/templates/{common}/approve", state=form["state"], sure="yes")
        rows = await p.rows("SELECT id FROM templates WHERE status = 'approved'")
        assert rows == [(common,)]


async def test_common_requirement_is_approved_in_the_panel(database):
    """Entering the date and approving does not make the bot ask for the university again."""
    config = read_template(Path("templates/umumiy.uz-latn.yaml")).config.model_dump(mode="json")
    async with panel(database) as p:
        boss = await p.entered()
        common = await p.w.add_template(None, approve=False, source_date=None, config=config)
        await p.w.add_template("Osiyo", approve=False, config=config)

        async def matters() -> bool:
            async with p.w.sessions() as session:
                return await TemplateService(TemplateRepository(session), True).university_matters()

        assert not await matters()
        page = await boss.get(f"/templates/{common}")
        assert "sanasini kiriting" in plain(page)
        answer = await edit(boss, common, source_date="2025-06-01")
        assert answer.status_code == 200 and number_in(answer) == common
        form = FormReader((await boss.get(f"/templates/{common}")).text).values
        await boss.post(f"/templates/{common}/approve", state=form["state"], sure="yes")
        rows = await p.rows(f"SELECT status, source_date FROM templates WHERE id = {common}")
        assert rows == [("approved", date(2025, 6, 1))]
        assert not await matters()


async def test_universities_are_not_repeated(database):
    async with panel(database) as p:
        boss = await p.entered()
        template = await p.w.add_template("Buxoro davlat universiteti")
        new = {"type": "state", "lang": "uz-latn"}
        answer = await boss.post("/templates/new", name="БУХОРО давлат университети", **new)
        assert answer.status_code == 422 and "Bunday nomli OTM bor" in plain(answer)
        answer = await boss.post("/templates/new", name="", **new)
        assert "To'liq nomini yozing" in plain(answer)
        answer = await boss.post("/templates/new", university_id="1", lang="uz-latn")
        assert "til va fakultet uchun shablon bor" in plain(answer)
        answer = await boss.post(
            "/templates/new", university_id="1", lang="ru", faculty="Tarix", copy_from=str(template)
        )
        assert answer.status_code == 200
        rows = await p.rows("SELECT university_id, faculty, lang FROM templates ORDER BY id")
        assert rows == [(1, None, "uz-latn"), (1, "Tarix", "ru")]
        answer = await boss.post("/templates/new", university_id="0", lang="ru")
        assert answer.status_code == 200

        assert "Buxoro" in plain(await boss.get("/templates", q="бухоро"))
        assert "topilmadi" in plain(await boss.get("/templates", q="samarqand"))
        await boss.post("/universities/1", name="Buxoro universiteti", type="private")
        assert await p.rows("SELECT name, type, is_active FROM universities") == [
            ("Buxoro universiteti", "private", False)
        ]
        assert await p.w.catalog.search("buxoro") == []


async def test_names_are_not_code(database):
    async with panel(database) as p:
        boss = await p.entered()
        await p.w.add_template("<script>alert(1)</script>")
        for path in ("/templates", "/universities/1", "/templates/1", "/templates/1/edit"):
            page = await boss.get(path)
            assert "<script>alert" not in page.text and "&lt;script&gt;" in page.text


async def test_trial_files_are_not_kept(database):
    async with panel(database) as p:
        boss, w = await p.entered(), p.w
        template = await w.add_template("Birinchi", approve=False)
        url, file = f"/templates/{template}/trials", {"file": ("a.docx", docx("matn"))}
        answer = await boss.post(url, files={"file": ("a.pdf", b"x")})
        assert "DOCX yoki DOC" in plain(answer) and not w.storage.files

        await boss.post(url, files=file)
        await p.trials.process(1)
        page = await boss.get("/trials/1")
        assert "Kamchiliklar: 1 ta. Betlar: 60." in plain(page) and "hx-get" not in page.text
        report = await boss.get("/trials/1/report")
        assert report.content == b"%PDF-report"
        assert report.headers["content-disposition"].startswith("attachment")
        assert [key.rsplit("/")[-1] for key in w.storage.files] == ["report.pdf"]

        w.engine.result = EngineResult(error="damaged")
        await boss.post(url, files=file)
        await p.trials.process(2)
        assert "Fayl buzilgan" in plain(await boss.get("/trials/2"))
        w.engine.result = RuntimeError("x")
        await boss.post(url, files=file)
        await p.trials.process(3)
        assert (await boss.get("/trials/3/report")).status_code == 404
        assert len(w.storage.files) == 1

        hours = KEEP_TIME.total_seconds() / 3600 + 1
        await p.change(
            f"UPDATE template_trials SET created_at = now() - interval '{hours} hours' WHERE id < 3"
        )
        assert await p.trials.purge() == 2
        assert not w.storage.files
        assert await p.rows("SELECT id FROM template_trials") == [(3,)]


async def test_lost_trials_are_found(database):
    async with panel(database) as p:
        boss, w = await p.entered(), p.w
        template = await w.add_template("Birinchi", approve=False)
        for _ in range(2):
            file = {"file": ("a.docx", b"PK")}
            await boss.post(f"/templates/{template}/trials", files=file)
        old = "now() - interval '1 hour'"
        await p.change(f"UPDATE template_trials SET created_at = {old}")
        await p.change(
            f"UPDATE template_trials SET status = 'running', started_at = {old} WHERE id = 2"
        )
        w.queue.trials.clear()
        await p.trials.recover()
        assert w.queue.trials == [1]
        rows = await p.rows("SELECT status, error FROM template_trials ORDER BY id")
        assert rows == [(CheckStatus.QUEUED, None), (CheckStatus.FAILED, "timeout")]


def test_list_of_sections_is_complete():
    config = TemplateConfig.model_validate({"sections": [{"key": key} for key in SectionKey]})
    assert {f"sections.{key}.on" for key in SectionKey} <= to_form(config).keys()
