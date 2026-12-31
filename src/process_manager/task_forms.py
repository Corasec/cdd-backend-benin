"""The forms of the tasks, as the mobile app 1.0.0 expects them.

A form is a list of pages {"page": JSON schema, "options": display}. The app adds a text
of `i18n` after each label: `required` or `optional`. An `i18n` replaces the default one
as a whole: a text which is missing is displayed as "undefined".
"""

from copy import deepcopy

from django.utils.translation import gettext, gettext_lazy

FIELD_TEXTS = {"required": "*", "optional": ""}
# the default texts of the app are in English, with nothing after a required field
DEFAULT_TEXTS = {"required": "", "optional": " (facultatif)"}
LIST_TEXTS = {**FIELD_TEXTS, "add": "Ajouter", "remove": "x", "up": "", "down": ""}


def repair_form(form):
    """(corrected copy, [corrections], [what a person has to check])."""
    form = deepcopy(form or [])
    fixes, remarks = [], []
    for page in form:
        schema, options = page.get("page"), page.get("options")
        if isinstance(schema, dict) and isinstance(options, dict):
            _repair(schema, options, gettext("formulaire"), fixes, remarks)
            _translate(schema, options, fixes)
    return form, fixes, remarks


def _translate(schema, options, fixes):
    """Give the optional fields a French text, where the default one is displayed."""
    if isinstance(options.get("i18n"), dict) or schema.get("type") != "object":
        return  # these texts are also the ones of everything below
    required = schema.get("required") or []
    for key, field in (schema.get("properties") or {}).items():
        current = (options.get("fields") or {}).get(key) or {}
        if isinstance(current.get("i18n"), dict):
            continue
        # for the app, a boolean is never optional
        if key not in required and field.get("type") != "boolean":
            texts = LIST_TEXTS if field.get("type") == "array" else {}
            current = {**current, "i18n": {**texts, **DEFAULT_TEXTS}}
            options.setdefault("fields", {})[key] = current
            name = current.get("label") or key
            fixes.append(
                gettext("{name} : « (optional) » remplacé par « (facultatif) »").format(
                    name=name
                )
            )
        else:
            _translate(field, current, fixes)


def _repair(schema, options, name, fixes, remarks):
    is_list = schema.get("type") == "array"
    texts = options.get("i18n")
    if isinstance(texts, dict):
        if is_list:
            _move_labels(schema.get("items") or {}, options, name, fixes, remarks)
        expected = LIST_TEXTS if is_list else FIELD_TEXTS
        missing = [key for key in expected if texts.get(key) is None]
        if missing:
            texts.update({key: expected[key] for key in missing})
            fixes.append(
                gettext("{name} : texte manquant ({names})").format(
                    name=name, names=", ".join(missing)
                )
            )

    if is_list:
        item = options.get("item")
        if isinstance(item, dict):
            _repair(schema.get("items") or {}, item, name, fixes, remarks)
        return
    properties = schema.get("properties") or {}
    fields = options.get("fields") or {}
    for key in list(fields):
        real = key.strip()
        if key in properties:
            continue
        if real in properties and real not in fields:
            fields[real] = fields.pop(key)
            fixes.append(
                gettext("{name} : libellé de « {real} » relié à son champ").format(
                    name=name, real=real
                )
            )
        else:
            remarks.append(
                gettext(
                    "{name} : libellé de « {real} », un champ qui n'existe pas"
                ).format(name=name, real=real)
            )
    for key in schema.get("required") or []:
        if key not in properties:
            remarks.append(
                gettext("{name} : « {key} » est obligatoire mais n'existe pas").format(
                    name=name, key=key
                )
            )
    for key, value in fields.items():
        if key in properties and isinstance(value, dict):
            _repair(properties[key], value, value.get("label") or key, fixes, remarks)


def _move_labels(schema, options, name, fixes, remarks):
    """Labels of the fields of a list, written among the texts of its buttons."""
    texts, properties = options["i18n"], schema.get("properties") or {}
    for key in [key for key, value in texts.items() if isinstance(value, dict)]:
        if key not in properties:
            remarks.append(
                gettext(
                    "{name} : libellé de « {key} », un champ qui n'existe pas"
                ).format(name=name, key=key)
            )
            continue
        fields = options.setdefault("item", {}).setdefault("fields", {})
        # what is already at the right place is kept
        fields[key] = {**texts.pop(key), **fields.get(key, {})}
        label = fields[key].get("label") or key
        fixes.append(
            gettext("{name} : libellé « {label} » remis sur son champ").format(
                name=name, label=label
            )
        )


TYPES = {
    "string": gettext_lazy("Texte"),
    "number": gettext_lazy("Nombre"),
    "integer": gettext_lazy("Nombre entier"),
    "boolean": gettext_lazy("Oui ou non"),
    "array": gettext_lazy("Liste à remplir"),
    "object": gettext_lazy("Groupe"),
}


def describe_form(form):
    """The fields of a form, in order: [{"label", "type", "required", "depth"}]."""
    fields = []
    for page in form or []:
        fields += _describe(page.get("page") or {}, page.get("options") or {}, 0)
    return fields


def _describe(schema, options, depth):
    required = schema.get("required") or []
    for key, field in (schema.get("properties") or {}).items():
        display = (options.get("fields") or {}).get(key) or {}
        kind = TYPES.get(field.get("type"), field.get("type"))
        if field.get("enum"):
            kind = gettext("Choix : {names}").format(
                names=", ".join(choices(field["enum"]))
            )
        elif field.get("format") == "date":
            kind = gettext("Date")
        yield {
            "label": display.get("label") or key,
            "help": display.get("help"),
            "type": kind,
            # for the app, a boolean always has an answer
            "required": key in required or field.get("type") == "boolean",
            "depth": depth,
        }
        if field.get("type") == "array":
            field, display = field.get("items") or {}, display.get("item") or {}
        yield from _describe(field, display, depth + 1)


def choices(enum):
    return [str(value) for value in (enum.values() if isinstance(enum, dict) else enum)]
