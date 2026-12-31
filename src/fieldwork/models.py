"""The work of the agents in MySQL: localities, tasks, answers and files.

These tables will replace the CouchDB databases. Until an agent uses the new app, they
are only a copy, made by `fieldwork.couchdb`.

`db_constraint=False`: an older version of the server, which ignores these tables, can
still delete an agent or a task of the process.
"""

import hashlib
import json

from datetime import timedelta

from django.db import models
from django.db.models import Q
from django.utils import timezone

from fieldwork.fields import OrderedJSONField


class Level(models.Model):
    """A locality, from the department to the village."""

    id = models.CharField(max_length=32, primary_key=True)
    name = models.CharField(max_length=255)
    type = models.CharField(max_length=32)
    # not a foreign key: the parent can arrive later, and the country is not a locality
    parent_id = models.CharField(max_length=32, blank=True, db_index=True)

    def __str__(self):
        return self.name


class AgentRecord(models.Model):
    """What is known about an agent, and where the work of this agent is read."""

    COUCHDB, APP = "couchdb", "app"

    agent = models.OneToOneField(
        "authentication.Facilitator",
        on_delete=models.CASCADE,
        related_name="record",
        db_constraint=False,
    )
    # the only place where the work can change: the app 1.0.0 writes to CouchDB, the
    # new one to these tables
    source = models.CharField(
        max_length=8,
        default=COUCHDB,
        choices=[(COUCHDB, "CouchDB (1.0.0)"), (APP, "Nouvelle application")],
    )
    name = models.CharField(max_length=255, blank=True)
    sex = models.CharField(max_length=8, blank=True)
    phone = models.CharField(max_length=64, blank=True)
    email = models.CharField(max_length=255, blank=True)
    # None: never copied, nothing is known about the work of the agent
    copied_at = models.DateTimeField(null=True)
    # state of the CouchDB database at that time: the same one means nothing to copy
    couch_sequence = models.TextField(blank=True)

    def __str__(self):
        return self.name


class AgentLevel(models.Model):
    """A locality given to an agent, or one of its parents."""

    agent = models.ForeignKey(
        "authentication.Facilitator",
        on_delete=models.CASCADE,
        related_name="levels",
        db_constraint=False,
    )
    level_id = models.CharField(max_length=32)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["agent", "level_id"], name="one_level_by_agent"
            )
        ]

    def __str__(self):
        return f"{self.agent_id} {self.level_id}"


class FormVersion(models.Model):
    """The questions and the files asked for a task, as they were at some time.

    An answer keeps its version: changing a form never changes the meaning of the work
    already done.
    """

    task = models.ForeignKey(
        "process_manager.Task",
        on_delete=models.CASCADE,
        related_name="versions",
        db_constraint=False,
    )
    # a text: the JSON columns of MySQL lose the order of the questions
    content = models.TextField()
    digest = models.CharField(max_length=64)
    # the one given with a new task
    current = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "digest"], name="one_form_version")
        ]

    def __str__(self):
        return f"{self.task_id} {self.digest[:8]}"

    @classmethod
    def build(cls, task_id, form, files, accepts_files):
        """`files`: names of the files asked, in their order."""
        content = json.dumps(
            {"form": form or [], "files": files, "accepts_files": accepts_files},
            ensure_ascii=False,
        )
        digest = hashlib.sha256(content.encode()).hexdigest()
        return cls(task_id=task_id, content=content, digest=digest)

    @property
    def form(self):
        return json.loads(self.content)["form"]

    @property
    def files(self):
        return json.loads(self.content)["files"]


class AgentTask(models.Model):
    """A task of the process, to do by an agent in a locality."""

    agent = models.ForeignKey(
        "authentication.Facilitator",
        on_delete=models.CASCADE,
        related_name="tasks",
        db_constraint=False,
    )
    task = models.ForeignKey(
        "process_manager.Task",
        on_delete=models.CASCADE,
        related_name="agent_tasks",
        db_constraint=False,
    )
    level_id = models.CharField(max_length=32, db_index=True)
    version = models.ForeignKey(
        FormVersion,
        on_delete=models.RESTRICT,
        related_name="agent_tasks",
        db_constraint=False,
    )
    answers = OrderedJSONField(default=list)
    completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True)
    # written by the phone, with its own clock
    changed_at = models.DateTimeField(null=True)
    # what a person took from the hidden versions, see fieldwork.versions
    choices = models.JSONField(default=list)
    # no longer in the database of the agent: kept here, never deleted
    removed = models.BooleanField(default=False)
    couch_id = models.CharField(max_length=64, blank=True)
    couch_rev = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["agent", "level_id", "task"], name="one_task_by_level"
            )
        ]

    def __str__(self):
        return f"{self.agent_id} {self.level_id} {self.task_id}"


class AgentFile(models.Model):
    """A file of a task: received, still on the phone, or not added yet."""

    RECEIVED, PHONE, ABSENT = "received", "phone", "absent"

    agent_task = models.ForeignKey(
        AgentTask, on_delete=models.CASCADE, related_name="files"
    )
    position = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=255, blank=True)
    type = models.CharField(max_length=128, blank=True)
    status = models.CharField(
        max_length=8,
        choices=[
            (RECEIVED, "Reçue"),
            (PHONE, "Restée sur le téléphone"),
            (ABSENT, "Absente"),
        ],
    )
    # in our storage if it is received, otherwise its place on the phone
    path = models.TextField(blank=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["agent_task", "position"], name="one_file_by_position"
            )
        ]

    def __str__(self):
        return f"{self.agent_task_id} {self.name}"


class OtherVersion(models.Model):
    """Another version of a task, which the dashboard has never shown.

    CONFLICT: two versions were sent, CouchDB shows only one of them.
    LATE: sent by the app 1.0.0 after the agent started to use the new one.
    """

    CONFLICT, LATE = "conflict", "late"
    TO_REVIEW, NOTHING_MORE, REVIEWED = "to_review", "nothing_more", "reviewed"

    agent_task = models.ForeignKey(
        AgentTask, on_delete=models.CASCADE, related_name="other_versions"
    )
    kind = models.CharField(
        max_length=8, choices=[(CONFLICT, "Conflit"), (LATE, "Envoi tardif")]
    )
    couch_rev = models.CharField(max_length=64)
    # the fields of the document that hold the work of the agent
    content = OrderedJSONField()
    # what it has and the version shown does not: files, answers, completed
    missing = models.JSONField(default=dict)
    status = models.CharField(
        max_length=16,
        choices=[
            (TO_REVIEW, "À examiner"),
            (NOTHING_MORE, "Rien de plus"),
            (REVIEWED, "Examinée"),
        ],
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["agent_task", "couch_rev"], name="one_other_version"
            )
        ]

    def __str__(self):
        return f"{self.agent_task_id} {self.kind} {self.couch_rev}"


class CopyState(models.Model):
    """The last copy of all the agents: a single line, also used as a lock."""

    # a copy which gives no news for this time has been killed
    ABANDONED_AFTER = timedelta(minutes=15)
    LATE_AFTER = timedelta(hours=1)

    running_since = models.DateTimeField(null=True)
    # everything sent before this time is in MySQL
    copied_at = models.DateTimeField(null=True)
    failures = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.copied_at}"

    @classmethod
    def start(cls):
        """The time of the start, or None if another copy is running."""
        now = timezone.now()
        cls.objects.get_or_create(pk=1)
        free = Q(running_since=None) | Q(running_since__lt=now - cls.ABANDONED_AFTER)
        return now if cls.objects.filter(free, pk=1).update(running_since=now) else None

    @classmethod
    def keep(cls):
        cls.objects.filter(pk=1).update(running_since=timezone.now())

    @classmethod
    def stop(cls, **values):
        cls.objects.filter(pk=1).update(running_since=None, **values)

    @property
    def is_late(self):
        return self.copied_at < timezone.now() - self.LATE_AFTER
