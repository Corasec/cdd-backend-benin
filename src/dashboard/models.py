from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy


class MaintenanceRun(models.Model):
    """A trial or an execution of a maintenance command, kept as a log.

    The browser asks for the targets one after the other: `waiting` holds the ones not
    treated yet, `results` what was done (or would be done) for the others.
    """

    RUNNING, DONE, STOPPED = "running", "done", "stopped"
    EXECUTION = "execution"

    id = models.BigAutoField(primary_key=True)
    command = models.CharField(max_length=32)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        # an older version of the server can still delete an account
        db_constraint=False,
    )
    user_name = models.CharField(max_length=255)
    options = models.JSONField(default=dict)
    # the choices as shown to the reader, without any password
    summary = models.TextField(blank=True)
    # the trial which was read before this execution, empty for a trial
    trial = models.OneToOneField(
        "self", null=True, on_delete=models.PROTECT, related_name="execution"
    )
    status = models.CharField(
        max_length=8,
        default=RUNNING,
        choices=[
            (RUNNING, gettext_lazy("En cours")),
            (DONE, gettext_lazy("Terminé")),
            (STOPPED, gettext_lazy("Interrompu")),
        ],
    )
    # unique: the database refuses two executions at the same time
    lock = models.CharField(max_length=16, null=True, unique=True)
    waiting = models.JSONField(default=list)
    results = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return f"{self.command} {self.pk}"

    @property
    def is_trial(self):
        return self.trial_id is None

    @property
    def treated(self):
        return len(self.results)

    @property
    def size(self):
        return len(self.results) + len(self.waiting)

    @property
    def changes(self):
        return sum(result["count"] for result in self.results)

    @property
    def errors(self):
        return sum(1 for result in self.results if result.get("error"))

    @property
    def useful_results(self):
        return [r for r in self.results if r["count"] or r.get("error")]


class LevelPosition(models.Model):
    """Position of a locality, kept out of the CouchDB base sent to the phones."""

    APPROXIMATE, VALIDATED = "approximate", "validated"

    id = models.BigAutoField(primary_key=True)
    # administrative_id of the locality
    level_id = models.CharField(max_length=32, unique=True)
    latitude = models.FloatField()
    longitude = models.FloatField()
    source = models.CharField(max_length=64)
    status = models.CharField(
        max_length=16,
        default=APPROXIMATE,
        choices=[
            (APPROXIMATE, gettext_lazy("Approximative")),
            (VALIDATED, gettext_lazy("Validée")),
        ],
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.level_id} ({self.latitude}, {self.longitude})"
