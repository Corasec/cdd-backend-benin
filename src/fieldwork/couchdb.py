"""Copies the work of the agents from CouchDB to MySQL.

One way only: nothing here writes to CouchDB. A copy can be made again at any time, it
only treats what has changed. What disappears from CouchDB is marked, never deleted.
"""

from collections import Counter
from copy import deepcopy

from django.db import transaction
from django.utils import timezone

from attachments.utils import get_proof_of_work_key
from dashboard import statistics
from fieldwork.models import (
    AgentFile,
    AgentLevel,
    AgentRecord,
    AgentTask,
    FormVersion,
    Level,
    OtherVersion,
)
from no_sql_client import NoSQLClient
from process_manager.models import Task

WORK_FIELDS = [
    "form_response",
    "attachments",
    "completed",
    "completed_date",
    "last_updated",
]
TASK_FIELDS = [
    "version",
    "answers",
    "completed",
    "completed_at",
    "changed_at",
    "removed",
    "couch_id",
    "couch_rev",
]


def get_date(value):
    date = statistics.parse_date(value)
    return date and date.replace(tzinfo=statistics.PHONE_ZONE)


def get_attachments(doc):
    return [
        (position, attachment)
        for position, attachment in enumerate(doc.get("attachments") or [])
        if isinstance(attachment, dict)
    ]


def get_name(attachment):
    name = attachment.get("name")
    # the app 1.0.0 sometimes puts the name in another level
    return str((name.get("name") if isinstance(name, dict) else name) or "")


def get_uri(attachment):
    """Without the signature, which is only valid for a short time."""
    file = attachment.get("attachment")
    uri = file.get("uri") if isinstance(file, dict) else None
    return str(uri or "").split("?")[0]


def read_file(position, attachment):
    uri = get_uri(attachment)
    key = None if uri.startswith("file:") else get_proof_of_work_key(uri)
    if key:
        status = AgentFile.RECEIVED
    else:
        status = AgentFile.PHONE if uri.startswith("file:") else AgentFile.ABSENT
    return AgentFile(
        position=position,
        name=get_name(attachment)[:255],
        type=str(attachment.get("type") or "")[:128],
        status=status,
        path=key or uri,
    )


def get_answers(value, path=()):
    """{path: answer} of the questions with an answer."""
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        # False: a box never touched looks the same as "no"
        return {} if value in (None, "", False) else {path: value}
    answers = {}
    for key, item in items:
        answers.update(get_answers(item, (*path, str(key))))
    return answers


def get_missing(other, shown):
    """What the document `other` has, and `shown` does not."""

    def received(doc):
        files = [read_file(*item) for item in get_attachments(doc)]
        return {file.name: file.path for file in files if file.status == file.RECEIVED}

    missing = {}
    files = {n: p for n, p in received(other).items() if n not in received(shown)}
    if files:
        missing["files"] = files
    known = get_answers(shown.get("form_response"))
    # sorted: the JSON columns of MySQL do not keep the order of the answers
    answers = sorted(
        "/".join(path)
        for path in get_answers(other.get("form_response"))
        if path not in known
    )
    if answers:
        missing["answers"] = answers
    if other.get("completed") and not shown.get("completed"):
        missing["completed"] = True
    return missing


def get_work(doc):
    """The work of the agent in a document, without the signatures of the files."""
    work = {field: doc.get(field) for field in WORK_FIELDS}
    work["attachments"] = [
        {
            **attachment,
            "attachment": (
                {**attachment["attachment"], "uri": get_uri(attachment)}
                if isinstance(attachment.get("attachment"), dict)
                else attachment.get("attachment")
            ),
        }
        for _, attachment in get_attachments(doc)
    ]
    return work


def apply_choices(doc, choices, contents):
    """The document with what a person took from the hidden versions.

    `contents`: {id: content of a version}. The phone has the last word: a choice is
    ignored if the agent has changed the same thing since.
    """
    doc = {**doc, "form_response": deepcopy(doc.get("form_response") or [])}
    doc["attachments"] = list(doc.get("attachments") or [])
    for choice in choices:
        other = contents.get(choice["version"])
        if other is not None:
            APPLY[choice["kind"]](doc, other, choice)
    return doc


def _apply_answer(doc, other, choice):
    number, field = choice["key"].split("/", 1)
    number, pages = int(number), doc["form_response"]
    while len(pages) <= number:
        pages.append({})
    if not isinstance(pages[number], dict):
        pages[number] = {}
    if pages[number].get(field) == choice["instead"]:
        pages[number][field] = other["form_response"][number][field]


def _apply_file(doc, other, choice):
    taken = next(
        attachment
        for position, attachment in get_attachments(other)
        if read_file(position, attachment).path == choice["path"]
    )
    same_name = [
        (position, read_file(position, attachment).status)
        for position, attachment in get_attachments(doc)
        if get_name(attachment) == choice["key"]
    ]
    if any(status == AgentFile.RECEIVED for _, status in same_name):
        return
    if same_name:
        doc["attachments"][same_name[0][0]] = taken
    else:
        doc["attachments"].append(taken)


def _apply_completed(doc, other, choice):
    date = get_date(doc.get("last_updated"))
    if (date and date.timestamp()) == choice["instead"]:
        doc["completed"] = True
        doc["completed_date"] = other.get("completed_date")


APPLY = {
    "answer": _apply_answer,
    "file": _apply_file,
    "completed": _apply_completed,
}


class Forms:
    """The known versions of the forms, completed with the ones found in documents."""

    def __init__(self):
        self.versions = {(v.task_id, v.digest): v for v in FormVersion.objects.all()}
        self.new = []

    def get(self, doc):
        names = [get_name(attachment) for _, attachment in get_attachments(doc)]
        version = FormVersion.build(
            doc["sql_id"],
            doc.get("form"),
            # the app 1.0.0 sometimes repeats a file
            list(dict.fromkeys(names)),
            bool(doc.get("support_attachments")),
        )
        key = (version.task_id, version.digest)
        if key not in self.versions:
            self.versions[key] = version
            self.new.append(version)
        return self.versions[key]

    def save(self):
        for version in self.new:
            version.save()
        self.new = []


def read_levels():
    docs = NoSQLClient().read_all("administrative_levels")
    return [
        statistics.Level(
            str(doc["administrative_id"]),
            doc.get("name") or "",
            doc.get("administrative_level") or "",
            str(doc.get("parent_id") or ""),
        )
        for doc in docs
        if doc.get("type") == "administrative_level" and doc.get("administrative_id")
    ]


def copy_levels(write):
    """The numbers of localities created, and changed."""
    known = Level.objects.in_bulk()
    new, changed = [], []
    items = read_levels()
    for item in items:
        level = Level(
            id=item.id, name=item.name, type=item.type, parent_id=item.parent_id
        )
        old = known.get(item.id)
        if old is None:
            new.append(level)
        elif (old.name, old.type, old.parent_id) != (item.name, *item[2:]):
            changed.append(level)
    if write:
        with transaction.atomic():
            Level.objects.bulk_create(new)
            Level.objects.bulk_update(changed, ["name", "type", "parent_id"])
            if items:
                # an empty answer is a failure, not the end of all the localities
                ids = {item.id for item in items}
                Level.objects.filter(
                    pk__in=[id for id in known if id not in ids]
                ).delete()
        statistics.forget_agent("levels")
    return len(new), len(changed)


def copy_forms(write):
    """The names of the tasks whose current form changes."""
    forms = Forms()
    tasks = dict(Task.objects.values_list("pk", "name"))
    docs = [
        doc
        for doc in NoSQLClient().read_all("process_design")
        if doc.get("type") == "task" and doc.get("sql_id") in tasks
    ]
    current = [forms.get(doc) for doc in docs]
    changed = [version for version in current if not version.current]
    if write:
        with transaction.atomic():
            forms.save()
            FormVersion.objects.filter(
                task_id__in=[version.task_id for version in changed]
            ).update(current=False)
            FormVersion.objects.filter(pk__in=[v.pk for v in changed]).update(
                current=True
            )
    return [tasks[version.task_id] for version in changed]


class AgentCopy:
    """What changes in MySQL to have the same work as the database of an agent."""

    def __init__(self, agent):
        self.agent = agent
        self.client = NoSQLClient()
        self.forms = Forms()
        self.count = Counter()
        self.unknown = []  # tasks which are not in the process
        self.new, self.changed, self.removed, self.files = [], [], [], []
        self.new_versions, self.changed_versions = [], []
        docs = self.client.read_all(agent.no_sql_db_name)
        self.docs = [doc for doc in docs if doc.get("type") == "task"]
        self.profile = next((d for d in docs if d.get("type") == "facilitator"), {})
        self.record = AgentRecord.objects.filter(agent=agent).first() or AgentRecord(
            agent=agent
        )
        self.level_ids = statistics.assigned_level_ids(self.profile)
        self.known_levels = set(agent.levels.values_list("level_id", flat=True))
        self.known = {(t.level_id, t.task_id): t for t in agent.tasks.all()}
        self.other_versions = {}
        for version in OtherVersion.objects.filter(agent_task__agent=agent):
            self.other_versions.setdefault(version.agent_task_id, {})[
                version.couch_rev
            ] = version
        if self.record.source == AgentRecord.APP:
            self.plan_late_work()
        else:
            self.plan()
        # before the writing, which gives their ids to the lines
        self.changes = self.count_changes()
        self.to_review = self.get_work_to_review()

    def plan(self):
        process = set(Task.objects.values_list("pk", flat=True))
        seen = set()
        for doc in self.docs:
            key = (str(doc.get("administrative_level_id")), doc.get("sql_id"))
            if key[1] not in process:
                self.unknown.append(str(doc.get("name")))
                continue
            seen.add(key)
            task = self.known.get(key)
            if task is None:
                task = AgentTask(agent=self.agent, level_id=key[0], task_id=key[1])
                self.new.append(task)
            elif task.couch_rev != doc["_rev"] or task.removed:
                self.changed.append(task)
            shown = self.get_shown(task, doc)
            if task.couch_rev != doc["_rev"] or task.removed:
                self.fill(task, doc, shown)
            self.plan_conflicts(task, shown)
        for key, task in self.known.items():
            if key not in seen and not task.removed:
                task.removed = True
                self.removed.append(task)

    def get_shown(self, task, doc):
        if not task.choices:
            return doc
        versions = self.other_versions.get(task.pk, {}).values()
        return apply_choices(doc, task.choices, {v.pk: v.content for v in versions})

    def fill(self, task, doc, shown):
        """`shown`: the document with the choices made between its versions."""
        task.version = self.forms.get(doc)
        task.answers = shown.get("form_response") or []
        task.completed = bool(shown.get("completed"))
        task.completed_at = get_date(shown.get("completed_date"))
        task.changed_at = get_date(doc.get("last_updated"))
        task.removed = False
        task.couch_id, task.couch_rev = doc["_id"], doc["_rev"]
        for position, attachment in get_attachments(shown):
            file = read_file(position, attachment)
            file.agent_task = task
            self.files.append(file)
            self.count[file.status] += 1

    def plan_conflicts(self, task, doc):
        for rev in doc.get("_conflicts") or []:
            version = self.other_versions.get(task.pk, {}).get(rev)
            if version is None:
                other = self.client.read_revision(
                    self.agent.no_sql_db_name, doc["_id"], rev
                )
                self.add_version(task, OtherVersion.CONFLICT, rev, other, doc)
                continue
            missing = get_missing(version.content, doc)
            if version.missing != missing and version.status != version.REVIEWED:
                version.missing = missing
                version.status = self.get_status(missing)
                self.changed_versions.append(version)

    def plan_late_work(self):
        """The new app is the source: only look for what came after it, elsewhere."""
        known = {task.couch_id: task for task in self.known.values() if task.couch_id}
        for doc in self.docs:
            task = known.get(doc["_id"])
            if task is None or doc["_rev"] == task.couch_rev:
                continue
            if doc["_rev"] not in self.other_versions.get(task.pk, {}):
                self.add_version(
                    task, OtherVersion.LATE, doc["_rev"], doc, self.as_document(task)
                )

    @staticmethod
    def as_document(task):
        """The work kept in MySQL, to compare it with a document."""
        return {
            "form_response": task.answers,
            "completed": task.completed,
            "attachments": [
                {"name": file.name, "attachment": {"uri": file.path}}
                for file in task.files.all()
            ],
        }

    @staticmethod
    def get_status(missing):
        return OtherVersion.TO_REVIEW if missing else OtherVersion.NOTHING_MORE

    def add_version(self, task, kind, rev, other, shown):
        missing = get_missing(other, shown)
        version = OtherVersion(
            agent_task=task,
            kind=kind,
            couch_rev=rev,
            content=get_work(other),
            missing=missing,
            status=self.get_status(missing),
        )
        self.new_versions.append(version)

    def count_changes(self):
        """Number of tasks to write."""
        written = {id(task) for task in self.new + self.changed}
        others = {id(version.agent_task) for version in self.new_versions} - written
        return len(self.new) + len(self.changed) + len(self.removed) + len(others)

    def get_work_to_review(self):
        """The tasks with some work that the dashboard has never shown."""
        versions = self.new_versions + self.changed_versions
        return {
            (v.agent_task.level_id, v.agent_task.task_id): v.missing
            for v in versions
            if v.status == v.TO_REVIEW
        }

    def write(self):
        with transaction.atomic():
            if self.record.source == AgentRecord.COUCHDB:
                self.write_work()
            for version in self.new_versions:
                version.agent_task_id = version.agent_task.pk
            OtherVersion.objects.bulk_create(self.new_versions, batch_size=200)
            OtherVersion.objects.bulk_update(
                self.changed_versions, ["missing", "status"]
            )

    def write_work(self):
        self.forms.save()
        for task in self.new + self.changed:
            task.version_id = task.version.pk
        self.write_profile()
        AgentTask.objects.bulk_create(self.new, batch_size=200)
        if any(task.pk is None for task in self.new):
            # MySQL does not give the ids of the lines created together
            ids = {
                (level_id, task_id): pk
                for pk, level_id, task_id in self.agent.tasks.values_list(
                    "pk", "level_id", "task_id"
                )
            }
            for task in self.new:
                task.pk = ids[(task.level_id, task.task_id)]
        AgentTask.objects.bulk_update(self.changed, TASK_FIELDS, batch_size=100)
        AgentTask.objects.filter(pk__in=[task.pk for task in self.removed]).update(
            removed=True
        )
        AgentFile.objects.filter(agent_task__in=self.changed).delete()
        for file in self.files:
            file.agent_task_id = file.agent_task.pk
        AgentFile.objects.bulk_create(self.files, batch_size=500)

    def write_profile(self):
        for field in ("name", "sex", "phone", "email"):
            setattr(self.record, field, str(self.profile.get(field) or ""))
        self.record.copied_at = timezone.now()
        self.record.save()
        AgentLevel.objects.filter(agent=self.agent).exclude(
            level_id__in=self.level_ids
        ).delete()
        AgentLevel.objects.bulk_create(
            AgentLevel(agent=self.agent, level_id=level_id)
            for level_id in sorted(self.level_ids - self.known_levels)
        )
