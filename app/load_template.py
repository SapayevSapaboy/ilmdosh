"""Load a template: python -m app.load_template templates/<file>.yaml [--approve]"""

import argparse
import asyncio
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError
from sqlalchemy import URL

from app.config import get_settings
from app.db import transaction
from app.i18n import translate
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateError, TemplateInput, TemplateService
from docengine.template import missing_fields


def read_template(path: Path) -> TemplateInput:
    return TemplateInput.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


async def load(url: URL, data: TemplateInput, approve: bool) -> str:
    async with transaction(url) as session:
        service = TemplateService(TemplateRepository(session))
        template = await service.save(data)
        if approve:
            await service.approve(template.id)
        return translate("template.saved").format(
            id=template.id, version=template.version, status=template.status.value
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    try:
        data = read_template(args.path)
        print(asyncio.run(load(get_settings().database_url, data, args.approve)))
    except (OSError, yaml.YAMLError, ValidationError, TemplateError) as exc:
        print(translate("template.failed").format(error=exc), file=sys.stderr)
        return 1
    missing = missing_fields(data.config, data.lang)
    if data.source_date is None:
        missing.insert(0, "source_date")
    if data.source_name is None:
        missing.insert(0, "source_name")
    if missing:
        print(translate("template.missing"), *missing, sep="\n- ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
