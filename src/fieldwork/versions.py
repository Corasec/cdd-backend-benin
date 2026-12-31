"""The hidden versions of a task: compare them with the site, and keep a choice.

For each question, a whole answer is taken from one version: joining the lines of two
lists could give to a person the phone number of another one.
"""

from typing import NamedTuple

from django.db import transaction
from django.utils.translation import gettext

from dashboard.agents import AgentError
from dashboard.utils import structure_the_words
from fieldwork import sync
from fieldwork.couchdb import (
    get_answers,
    get_date,
)
from fieldwork.models import AgentFile, AgentRecord, AgentTask, OtherVersion

ANSWER, FILE, COMPLETED = "answer", "file", "completed"


class Option(NamedTuple):
    version_id: int
    value: object
    sent_at: object  # last change on the phone
    selected: bool


class Question(NamedTuple):
    """Something to choose: an answer, a file, or whether the task is completed."""

    kind: str
    key: str
    name: str
    current: object
    options: list

    @property
    def field(self):
        """Name in the page."""
        return f"{self.kind}:{self.key}"


def get_pages(answers):
    return [page if isinstance(page, dict) else {} for page in answers or []]


def name_values(options, value):
    """The value with the names of its fields, for `form_field.html`."""
    options = options if isinstance(options, dict) else {}
    if isinstance(value, list):
        return [name_values(options.get("item"), item) for item in value]
    if not isinstance(value, dict):
        return value
    fields = options.get("fields") or {}
    named = {}
    for key, item in value.items():
        field = fields.get(key) if isinstance(fields, dict) else None
        name = field.get("label") if isinstance(field, dict) else None
        named[key] = {
            "name": name or structure_the_words(key),
            "value": name_values(field, item),
        }
    return named


def get_questions(task):
    """The questions for which a hidden version has something else than the site."""
    versions = sorted(
        task.other_versions.filter(status=OtherVersion.TO_REVIEW),
        key=lambda v: str(get_date(v.content.get("last_updated")) or ""),
        reverse=True,
    )
    return [
        *get_answer_questions(task, versions),
        *get_file_questions(task, versions),
        *get_completed_question(task, versions),
    ]


def get_options(found, selected):
    """`found`: [(version, value)], the most recent first; the same value once."""
    options, values = [], []
    for version, value in found:
        if value not in values:
            values.append(value)
            options.append(
                Option(
                    version.pk,
                    value,
                    get_date(version.content.get("last_updated")),
                    selected and not options,
                )
            )
    return options


def get_answer_questions(task, versions):
    form = task.version.form
    current = get_pages(task.answers)
    found = {}
    for version in versions:
        for number, page in enumerate(get_pages(version.content.get("form_response"))):
            shown = current[number] if number < len(current) else {}
            for field, value in page.items():
                if get_answers(value) and value != shown.get(field):
                    found.setdefault((number, field), []).append((version, value))
    questions = []
    for (number, field), values in found.items():
        shown = (current[number] if number < len(current) else {}).get(field)
        options = form[number].get("options") if number < len(form) else None
        name = name_values(options, {field: shown})[field]["name"]
        field_options = ((options or {}).get("fields") or {}).get(field)
        questions.append(
            Question(
                ANSWER,
                f"{number}/{field}",
                name,
                {"name": name, "value": name_values(field_options, shown)},
                [
                    o._replace(
                        value={
                            "name": name,
                            "value": name_values(field_options, o.value),
                        }
                    )
                    # nothing on the site: taking the answer loses nothing
                    for o in get_options(values, selected=not get_answers(shown))
                ],
            )
        )
    return questions


def get_file_questions(task, versions):
    files = {}
    for file in task.files.all():
        # the app 1.0.0 sometimes repeats a file: the one received counts
        if file.name not in files or file.status == AgentFile.RECEIVED:
            files[file.name] = file
    found = {}
    for version in versions:
        for name in version.missing.get("files", {}):
            if name not in files or files[name].status != AgentFile.RECEIVED:
                found.setdefault(name, []).append(
                    (version, version.missing["files"][name])
                )
    return [
        Question(FILE, name, name, files.get(name), get_options(values, selected=True))
        for name, values in found.items()
    ]


def get_completed_question(task, versions):
    found = [(v, True) for v in versions if v.content.get("completed")]
    if task.completed or not found:
        return []
    # not selected: the agent may have opened the task again
    return [Question(COMPLETED, "", "", False, get_options(found, selected=False))]


class Recent(NamedTuple):
    """What keeping the most recent version of each answer would do for a task."""

    answers: dict  # for `decide`
    taken: list  # questions answered by a hidden version
    kept: list  # questions where the site stays
    less: list  # questions where another version has more answers
    undated: bool

    @property
    def is_simple(self):
        """Nobody has to look: the most recent version has nothing less."""
        return not self.less and not self.undated


def count_answers(value):
    """`value`: from `name_values`."""
    if isinstance(value, dict):
        return sum(count_answers(field["value"]) for field in value.values())
    if isinstance(value, list):
        return sum(map(count_answers, value))
    return int(value not in (None, "", False))


def get_recent(task):
    """An answer or a file that the site does not have is taken, whatever its date."""
    recent = Recent({}, [], [], [], undated=False)
    for question in get_questions(task):
        option = question.options[0]
        dates = (option.sent_at, task.changed_at)
        is_taken = option.selected
        if not is_taken:
            if None in dates:
                recent = recent._replace(undated=True)
            else:
                is_taken = option.sent_at > task.changed_at
        if is_taken:
            recent.answers[question.field] = str(option.version_id)
        (recent.taken if is_taken else recent.kept).append(question)
        if question.kind == ANSWER:
            values = [question.current, *(o.value for o in question.options)]
            counts = [count_answers(value["value"]) for value in values]
            if max(counts) > counts[1 if is_taken else 0]:
                recent.less.append(question)
    return recent


def decide(task, answers):
    """Save the choice of a person for all the hidden versions of a task.

    `answers`: {field of the question: id of a version}, the others keep the site.
    Returns the names of what is taken. CouchDB and the phone do not change.
    """
    return decide_all(task.agent, [(task, answers)])[0]


def decide_all(agent, choices):
    """The same for several tasks of an agent, copied once: [(task, answers)]."""
    with transaction.atomic():
        names = [save_choices(task, answers) for task, answers in choices]
        sync.copy_agent(agent)
    return names


def save_choices(task, answers):
    check_source(task)
    choices, names = [], []
    for question in get_questions(task):
        chosen = answers.get(question.field)
        if chosen in {str(option.version_id) for option in question.options}:
            choices.append(
                {
                    "kind": question.kind,
                    "key": question.key,
                    "version": int(chosen),
                    "instead": get_shown(task, question),
                }
            )
            if question.kind == FILE:
                # two files of a version can have the same name
                choices[-1]["path"] = next(
                    o.value for o in question.options if str(o.version_id) == chosen
                )
            names.append(question)
    task.other_versions.filter(status=OtherVersion.TO_REVIEW).update(
        status=OtherVersion.REVIEWED
    )
    kept = [
        c
        for c in task.choices
        if (c["kind"], c["key"]) not in {(n["kind"], n["key"]) for n in choices}
    ]
    # an empty revision: the task is copied again, with the choice
    AgentTask.objects.filter(pk=task.pk).update(choices=kept + choices, couch_rev="")
    return names


def cancel(task):
    """The hidden versions are to review again."""
    check_source(task)
    with transaction.atomic():
        AgentTask.objects.filter(pk=task.pk).update(choices=[], couch_rev="")
        task.other_versions.filter(status=OtherVersion.REVIEWED).update(
            status=OtherVersion.TO_REVIEW
        )
        sync.copy_agent(task.agent)


def check_source(task):
    """A choice is written by a new copy from CouchDB: impossible after the move."""
    if AgentRecord.objects.filter(agent=task.agent_id, source=AgentRecord.APP).exists():
        raise AgentError(
            gettext("Cet agent utilise la nouvelle application : choix impossible ici.")
        )


def get_shown(task, question):
    """What the choice replaces, to know later if the agent has changed it since."""
    if question.kind == ANSWER:
        number, field = question.key.split("/", 1)
        pages = get_pages(task.answers)
        return pages[int(number)].get(field) if int(number) < len(pages) else None
    if question.kind == COMPLETED:
        return task.changed_at and task.changed_at.timestamp()
    return None
