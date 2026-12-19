"""Names of fields, values and actions. A new field needs only a line in locales/admin.json."""

import hmac

from app.i18n import label
from app.services.admin.template_form import Change


def same(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def find(*keys: str) -> str | None:
    for key in keys:
        try:
            return label(key)
        except KeyError:
            continue
    return None


def field_label(path: str) -> str:
    name = path.rsplit(".", 1)[-1]
    return find(f"field.{path}", f"field.{name}") or name


def hint(path: str) -> str | None:
    return find(f"hint.{path}", f"hint.{path.rsplit('.', 1)[-1]}")


def path_label(path: str) -> str:
    """The full name of a field, for the list of differences."""
    if "." not in path or path == "sections.order":
        return find(f"change.{path}") or field_label(path)
    group, rest = path.split(".", 1)
    if group == "headings":
        level, rest = rest.split(".", 1)
        group = f"{group}.{level}"
    if group == "sections":
        key, rest = rest.split(".", 1)
        name = label(f"value.{key}")
        if rest.startswith("names."):
            return f"{name}: {label('field.names')}, {label('lang.' + rest[6:])}"
        return f"{name}: {field_label(rest)}"
    return f"{label('group.' + group)}: {field_label(f'{group}.{rest}')}"


def option(value: str) -> str:
    return find(f"option.{value}", f"value.{value}") or value


def change_text(change: Change, values: list[str]) -> str:
    """Free text is shown as it is: only values of lists have names."""
    if not values:
        return "—"
    path = change.path
    if path in ("source_name", "source_date") or ".names." in path:
        return " / ".join(values[0].splitlines())
    return ", ".join(option(value) for value in values)


def error_text(code: str | None) -> str:
    return find(f"error.{code}") or (code or "—")


def action_text(action: str) -> str:
    return find(f"action.{action}") or action
