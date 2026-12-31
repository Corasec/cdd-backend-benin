"""Trials and executions of the maintenance commands.

An execution only starts from a finished trial, recent and never used, of the same user.
The targets are treated one by one, at the request of the browser: a closed page stops
the work between two targets, and the command can simply be started again.
"""

import logging
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from dashboard.agents import AgentError
from dashboard.history.record import record_run
from dashboard.maintenance.commands import COMMANDS, MAX_LINES
from dashboard.models import MaintenanceRun

logger = logging.getLogger(__name__)

TRIAL_VALIDITY = timedelta(hours=1)
# without news of the browser, the run is considered as abandoned
ABANDONED_AFTER = timedelta(minutes=10)


class RunError(Exception):
    """The message is shown to the user."""


def stop_abandoned():
    MaintenanceRun.objects.filter(
        status=MaintenanceRun.RUNNING, updated_at__lt=timezone.now() - ABANDONED_AFTER
    ).update(status=MaintenanceRun.STOPPED, lock=None)


def start_trial(command, user, options, summary=""):
    return MaintenanceRun.objects.create(
        command=command.key,
        user=user,
        user_name=user.get_full_name() or user.username,
        options=options,
        summary=summary,
        waiting=command.targets(options),
    )


def refusal(trial, user):
    """Why this trial cannot be executed, or None."""
    if COMMANDS[trial.command].read_only or not trial.is_trial:
        return gettext("Cette vérification ne modifie rien.")
    if trial.status != MaintenanceRun.DONE:
        return gettext("L'essai n'est pas terminé.")
    if trial.user_id != user.pk:
        return gettext(
            "L'essai a été fait par un autre compte : refaites-le avec le vôtre."
        )
    if MaintenanceRun.objects.filter(trial=trial).exists():
        return gettext("Cet essai a déjà été exécuté.")
    if trial.updated_at < timezone.now() - TRIAL_VALIDITY:
        return gettext("Cet essai date de plus d'une heure : refaites-le.")
    if not trial.changes:
        return gettext("Il n'y a rien à faire.")
    return None


def execute(trial, user):
    """Start the execution of what the trial found."""
    message = refusal(trial, user)
    if message:
        raise RunError(message)
    stop_abandoned()
    # the results are in the order of the targets
    targets = [[r["target"], r["label"]] for r in trial.results if r["count"]]
    try:
        with transaction.atomic():
            run = MaintenanceRun.objects.create(
                command=trial.command,
                user=user,
                user_name=trial.user_name,
                options=trial.options,
                summary=trial.summary,
                trial=trial,
                lock=MaintenanceRun.EXECUTION,
                waiting=targets,
            )
    except IntegrityError as error:
        raise RunError(
            gettext(
                "Une autre commande est en cours. Réessayez quand elle sera terminée."
            )
        ) from error
    record_run(run)
    return run


@transaction.atomic
def step(run_id):
    """Treat the next target."""
    # the row stays locked: two requests can never treat the same target
    run = MaintenanceRun.objects.select_for_update().get(pk=run_id)
    if run.status != MaintenanceRun.RUNNING:
        return run
    if run.waiting:
        target, label = run.waiting.pop(0)
        result = {"target": target, "label": label, "count": 0, "lines": []}
        try:
            # an error of the database only cancels this target
            with transaction.atomic():
                count, lines = COMMANDS[run.command].run(
                    target, run.options, write=not run.is_trial
                )
            result.update(count=count, lines=lines[:MAX_LINES])
        except AgentError as error:
            result["error"] = str(error)
        except Exception:
            logger.exception("Maintenance %s: %s not treated", run.command, target)
            result["error"] = gettext(
                "Erreur du serveur, rien n'est confirmé pour cette ligne."
            )
        run.results.append(result)
    if not run.waiting:
        run.status = MaintenanceRun.DONE
        run.lock = None
        if not run.is_trial and "password_hash" in run.options:
            # no longer useful
            del run.options["password_hash"]
            MaintenanceRun.objects.filter(pk=run.trial_id).update(options=run.options)
    run.save()
    return run
