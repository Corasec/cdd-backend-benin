"""The maintenance commands of the dashboard.

A command gives its targets, usually agents, then treats them one by one. `run` computes
what has to be done and writes it only if `write` is true: the trial and the execution
follow the same path. It returns the number of changes and the lines to show.
"""

import re
from collections import Counter
from datetime import datetime

from django.contrib.auth.hashers import make_password

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard import statistics
from dashboard.agents import (
    AgentError,
    TaskPlan,
    create_agent,
    find_documents,
    get_agent_doc,
    is_started,
    plan_tasks,
    working_level_ids,
)
from dashboard.geo import places
from dashboard.maintenance import forms
from dashboard.models import LevelPosition
from no_sql_client import NoSQLClient, pop_failures
from process_manager.comparison import compare_facilitators, compare_process
from process_manager.models import Task
from process_manager.task_forms import repair_form

NO_DATE = "0000-00-00 00:00:00"
MAX_LINES = 200
FIELD_NAMES = {
    "name": "nom",
    "description": "description",
    "order": "position",
    "sql_id": "identifiant",
    "total_tasks": "nombre de tâches",
    "phase_name": "nom de la phase",
    "activity_name": "nom de l'étape",
    "administrative_level_name": "nom de la localité",
    "form": "formulaire",
    "attachments": "liste des pièces",
    "support_attachments": "pièces acceptées",
}


class Command:
    key = title = description = action = ""
    unit = "changement(s)"
    warning = ""
    form_class = None
    read_only = False
    dangerous = False

    def get_options(self, form):
        """The choices of the form, in a form that can be saved."""
        return {}

    def summary(self, form):
        return ""

    def targets(self, options):
        """[[id, name shown]]"""
        raise NotImplementedError

    def run(self, target, options, write):
        raise NotImplementedError


class AgentsCommand(Command):
    def get_options(self, form):
        return {
            "agents": [agent.pk for agent in form.cleaned_data["agents"]],
            "tasks": [task.pk for task in form.cleaned_data["tasks"]],
        }

    def summary(self, form):
        agents = form.cleaned_data["agents"]
        names = ", ".join(agent.username for agent in agents) or "tous"
        return f"Agents : {names}"

    def targets(self, options):
        # an agent chosen by name can be a test account
        agents = (
            Facilitator.objects.filter(pk__in=options["agents"])
            if options["agents"]
            else statistics.real_agents()
        )
        return [
            [agent.pk, f"{agent.username} ({agent.role})"]
            for agent in agents.order_by("username")
        ]

    def get_agent(self, target):
        agent = Facilitator.objects.filter(pk=target).first()
        if agent is None:
            raise AgentError("Cet agent n'existe plus.")
        return agent


def level_names(assigned):
    return {str(level["id"]): level["name"] for level in assigned}


class CompleteTasks(AgentsCommand):
    key = "completer-taches"
    title = "Compléter les tâches"
    description = (
        "Crée les tâches qui manquent aux agents dans leurs localités, par exemple "
        "après l'ajout d'une tâche au processus. Le travail déjà fait est conservé."
    )
    action = "Compléter les tâches"
    warning = (
        "Une tâche existante mise à jour est renvoyée au téléphone de l'agent. S'il l'a "
        "aussi modifiée hors ligne, une seule des deux versions est gardée : préférer "
        "un moment où les agents ont envoyé leur travail."
    )
    form_class = forms.CompleteTasksForm

    def get_options(self, form):
        return {**super().get_options(form), "update": form.cleaned_data["update"]}

    def summary(self, form):
        tasks = ", ".join(t.name for t in form.cleaned_data["tasks"]) or "toutes"
        update = "oui" if form.cleaned_data["update"] else "non"
        return (
            f"{super().summary(form)} ; tâches : {tasks} ; "
            f"mise à jour des tâches existantes : {update}"
        )

    def run(self, target, options, write):
        agent = self.get_agent(target)
        assigned = get_agent_doc(agent).get("administrative_levels") or []
        tasks = Task.objects.all()
        if options["tasks"]:
            tasks = tasks.filter(pk__in=options["tasks"])
        plan = plan_tasks(agent, assigned, tasks, update=options["update"])
        names = level_names(assigned)
        lines = [
            f"{names[str(doc['administrative_level_id'])]} : créer « {doc['name']} »"
            for doc in plan.new_tasks
        ]
        for doc, values in plan.changed:
            level = names.get(str(doc.get("administrative_level_id")), "")
            fields = ", ".join(FIELD_NAMES.get(field, field) for field in values)
            lines.append(f"{level} : mettre à jour « {doc['name']} » ({fields})")
        if write:
            plan.write()
            statistics.forget_agent(agent.no_sql_db_name)
        return len(lines), lines


def missing_files(task, absent=True):
    """The files of a completed task that the server never received.

    `absent`: also the files which were never added, sometimes because they are optional.
    """
    missing = []
    for attachment in task.get("attachments") or []:
        file = (attachment or {}).get("attachment")
        uri = file.get("uri") if isinstance(file, dict) else None
        if uri.startswith("file:") if uri else absent:
            name = (attachment or {}).get("name") or "pièce"
            reason = "restée sur le téléphone" if uri else "absente"
            missing.append(f"{name} ({reason})")
    return missing


class ReopenTasks(AgentsCommand):
    key = "rouvrir-taches"
    title = "Rouvrir les tâches sans pièce envoyée"
    description = (
        "Remet « non terminée » une tâche terminée dont une pièce jointe est restée sur le "
        "téléphone. Les réponses et les pièces reçues sont conservées."
    )
    action = "Rouvrir ces tâches"
    warning = (
        "Le pourcentage des agents concernés va baisser, et ils devront terminer ces "
        "tâches à nouveau. À faire quand les agents ont envoyé leur travail, et après "
        "les avoir prévenus."
    )
    unit = "tâche(s) à rouvrir"
    form_class = forms.ReopenTasksForm
    dangerous = True

    def get_options(self, form):
        return {**super().get_options(form), "absent": form.cleaned_data["absent"]}

    def summary(self, form):
        tasks = ", ".join(t.name for t in form.cleaned_data["tasks"]) or "aucune"
        absent = "oui" if form.cleaned_data["absent"] else "non"
        return (
            f"{super().summary(form)} ; tâches exclues : {tasks} ; "
            f"pièces jamais jointes : {absent}"
        )

    def run(self, target, options, write):
        agent = self.get_agent(target)
        assigned = get_agent_doc(agent).get("administrative_levels") or []
        names = level_names(assigned)
        working = {str(id) for id in working_level_ids(agent.role, assigned)}
        db = NoSQLClient().get_db(agent.no_sql_db_name)
        now = datetime.now()
        values = {
            "completed": False,
            "completed_date": NO_DATE,
            # same format as the mobile app
            "last_updated": f"{now.year}-{now.month}-{now.day} "
            f"{now.hour}:{now.minute}:{now.second}",
        }
        changed, lines = [], []
        for task in find_documents(db, ["task"]):
            level_id = str(task.get("administrative_level_id"))
            if (
                not task.get("completed")
                or not task.get("support_attachments")
                or task.get("sql_id") in options["tasks"]
                or level_id not in working
            ):
                continue
            missing = missing_files(task, options["absent"])
            if missing:
                changed.append((task, values))
                files = ", ".join(missing)
                lines.append(f"{names[level_id]} : « {task['name']} », {files}")
        if write:
            TaskPlan(db, [], changed).write()
            statistics.forget_agent(agent.no_sql_db_name)
        return len(lines), lines


def check_forms():
    """The defects of the forms, corrected by a command or not."""
    for task in find_documents(NoSQLClient().get_db("process_design"), ["task"]):
        _, fixes, remarks = repair_form(task.get("form"))
        if fixes:
            yield (
                f"« {task['name']} » : {len(fixes)} défaut(s) d'affichage, voir "
                "« Corriger les formulaires des tâches »"
            )
        for remark in remarks:
            yield f"« {task['name']} » : {remark}"


class CheckData(Command):
    key = "verifier-donnees"
    title = "Vérifier les données"
    description = (
        "Compare le processus et les comptes des agents entre MySQL et CouchDB, et "
        "contrôle les formulaires des tâches. "
        "Lecture seule : rien n'est modifié."
    )
    unit = "différence(s)"
    read_only = True

    def targets(self, options):
        return [
            ["process", "Projets, phases, étapes et tâches"],
            ["forms", "Formulaires des tâches"],
            ["agents", "Comptes et bases des agents"],
        ]

    def run(self, target, options, write):
        compare = {
            "process": compare_process,
            "forms": check_forms,
            "agents": compare_facilitators,
        }[target]
        lines = list(compare())
        return len(lines), lines


class RepairForms(Command):
    key = "corriger-formulaires"
    title = "Corriger les formulaires des tâches"
    description = (
        "Corrige l'affichage des formulaires sur le téléphone : « undefined » après un "
        "libellé, « (optional) » en anglais, libellés jamais affichés dans les listes. Seul le formulaire change : "
        "les réponses, les pièces et l'état des tâches sont conservés."
    )
    action = "Corriger ces formulaires"
    warning = (
        "Chaque tâche corrigée est renvoyée au téléphone de l'agent. S'il l'a aussi "
        "modifiée hors ligne, une seule des deux versions est gardée : préférer un "
        "moment où les agents ont envoyé leur travail."
    )
    unit = "formulaire(s) à corriger"
    form_class = forms.RepairFormsForm

    MODELS = "models"

    def get_options(self, form):
        return dict(form.cleaned_data)

    def summary(self, form):
        scopes = dict(form.fields["scope"].choices)
        completed = "oui" if form.cleaned_data["completed"] else "non"
        return f"{scopes[form.cleaned_data['scope']]} ; tâches terminées : {completed}"

    def targets(self, options):
        agents, models = Facilitator.objects.all(), []
        if options["scope"] == forms.RepairFormsForm.TEST:
            agents = agents.exclude(pk__in=statistics.real_agents().values("pk"))
        else:
            models = [[self.MODELS, "Modèles des tâches"]]
        return models + [
            [agent.pk, f"{agent.username} ({agent.role})"]
            for agent in agents.order_by("username")
        ]

    def run(self, target, options, write):
        if target == self.MODELS:
            return self.repair_models(write)
        agent = Facilitator.objects.filter(pk=target).first()
        if agent is None:
            raise AgentError("Cet agent n'existe plus.")
        in_detail = options["scope"] == forms.RepairFormsForm.TEST
        db = NoSQLClient().get_db(agent.no_sql_db_name)
        changed, lines = [], []
        for task in find_documents(db, ["task"]):
            if task.get("completed") and not options["completed"]:
                continue
            form, fixes, _ = repair_form(task.get("form"))
            if fixes:
                changed.append((task, {"form": form}))
                text = " ; ".join(fixes) if in_detail else f"{len(fixes)} correction(s)"
                level = task.get("administrative_level_name")
                lines.append(f"{level} : « {task['name']} », {text}")
        if write:
            TaskPlan(db, [], changed).write()
        return len(lines), lines

    def repair_models(self, write):
        """The forms copied in the new tasks, in CouchDB and in MySQL."""
        db = NoSQLClient().get_db("process_design")
        changed, lines = [], []
        for task in find_documents(db, ["task"]):
            form, fixes, _ = repair_form(task.get("form"))
            if fixes:
                changed.append((task, {"form": form}))
                lines.append(f"« {task['name']} » : {' ; '.join(fixes)}")
        rows = []
        for task in Task.objects.exclude(form=None):
            task.form, fixes, _ = repair_form(task.form)
            if fixes:
                rows.append(task)
                lines.append(f"« {task.name} » dans MySQL : {' ; '.join(fixes)}")
        if write:
            TaskPlan(db, [], changed).write()
            # not save(): it would also write the whole document
            Task.objects.bulk_update(rows, ["form"])
        return len(lines), lines


class CreateTrainingAccounts(Command):
    key = "creer-comptes-formation"
    title = "Créer des comptes de formation"
    description = (
        "Crée des comptes d'essai avec le rôle et les localités d'un agent existant, "
        "sans son travail. Ils ne comptent pas dans les statistiques."
    )
    action = "Créer ces comptes"
    unit = "compte(s) à créer"
    form_class = forms.TrainingAccountsForm

    def get_options(self, form):
        return {
            "model": form.cleaned_data["model"].pk,
            "number": form.cleaned_data["number"],
            "password_hash": make_password(form.cleaned_data["password"]),
        }

    def summary(self, form):
        return f"Sur le modèle de {form.cleaned_data['model'].username}"

    def targets(self, options):
        used = Facilitator.objects.filter(username__istartswith="formation")
        numbers = [
            int(match[1])
            for name in used.values_list("username", flat=True)
            if (match := re.fullmatch(r"formation(\d+)", name, re.IGNORECASE))
        ]
        first = max(numbers, default=0) + 1
        names = [f"formation{first + i}" for i in range(options["number"])]
        return [[name, name] for name in names]

    def run(self, target, options, write):
        model = Facilitator.objects.filter(pk=options["model"]).first()
        if model is None:
            raise AgentError("L'agent choisi comme modèle n'existe plus.")
        if Facilitator.objects.filter(username=target).exists():
            raise AgentError("Ce nom d'utilisateur est déjà utilisé.")
        assigned = get_agent_doc(model).get("administrative_levels") or []
        levels = len(working_level_ids(model.role, assigned))
        if write:
            create_agent(
                {
                    "username": target,
                    "password_hash": options["password_hash"],
                    "role": model.role,
                    "name": f"Formation {target.removeprefix('formation')}",
                    "sex": "M.",
                    "phone": "",
                    "email": "",
                    "administrative_levels": assigned,
                },
                training_mode=True,
            )
        return 1, [f"{target} : rôle {model.role}, {levels} localité(s)"]


class DeleteTrainingAccounts(Command):
    key = "supprimer-comptes-formation"
    title = "Supprimer des comptes de formation"
    description = (
        "Supprime les comptes de formation choisis et toutes leurs données. "
        "Les vrais agents ne sont pas proposés."
    )
    action = "Supprimer définitivement"
    warning = (
        "La suppression est définitive : les données ne peuvent pas être reprises."
    )
    unit = "compte(s) à supprimer"
    form_class = forms.DeleteTrainingAccountsForm
    dangerous = True

    def get_options(self, form):
        return {"agents": [agent.pk for agent in form.cleaned_data["agents"]]}

    def summary(self, form):
        return ", ".join(agent.username for agent in form.cleaned_data["agents"])

    def targets(self, options):
        agents = Facilitator.objects.filter(
            training_mode=True, pk__in=options["agents"]
        )
        return [[agent.pk, agent.username] for agent in agents.order_by("username")]

    def run(self, target, options, write):
        agent = Facilitator.objects.filter(training_mode=True, pk=target).first()
        if agent is None:
            raise AgentError("Ce compte de formation n'existe plus.")
        name = agent.no_sql_db_name
        nsc = NoSQLClient()
        exists = name in nsc.get_dbs()
        docs = find_documents(nsc.get_db(name), ["task"]) if exists else []
        count = Counter(is_started(doc) for doc in docs)
        if write:
            pop_failures()
            nsc.delete_user(agent.no_sql_user, name if exists else None)
            if pop_failures():
                # the account stays in the list, to try again
                raise AgentError("CouchDB n'a pas tout supprimé.")
            agent.delete()
            statistics.forget_agent(name)
        return 1, [
            f"{agent.username} : {sum(count.values())} tâche(s), "
            f"dont {count[True]} commencée(s)"
        ]


class PositionsCommand(Command):
    """By commune: a name is only looked for in its own commune."""

    def targets(self, options):
        communes = statistics.get_levels().of_type(ADMINISTRATIVE_LEVEL_TYPE.COMMUNE)
        return [[commune.id, commune.name] for commune in communes]

    def get_missing(self, target):
        """[(locality, Match)] of the localities without a position."""
        levels = statistics.get_levels()
        if target not in levels:
            raise AgentError("Cette commune n'existe plus.")
        matches = places.match_commune(levels[target], levels)
        known = set(
            LevelPosition.objects.filter(
                level_id__in=[level.id for level, _ in matches]
            ).values_list("level_id", flat=True)
        )
        return [(level, match) for level, match in matches if level.id not in known]


class FillPositions(PositionsCommand):
    key = "remplir-positions"
    title = "Remplir les positions des localités"
    description = (
        "Cherche les communes, arrondissements et villages dans des sources publiques "
        "(GeoNames et OpenStreetMap, déjà dans l'application) et enregistre une position "
        "approximative quand le lieu est sûr. Une position déjà connue ne change pas."
    )
    action = "Enregistrer ces positions"
    unit = "position(s) trouvée(s)"

    def run(self, target, options, write):
        found = [(level, m.place) for level, m in self.get_missing(target) if m.place]
        if write:
            LevelPosition.objects.bulk_create(
                [
                    LevelPosition(
                        level_id=level.id,
                        latitude=place.latitude,
                        longitude=place.longitude,
                        source=place.source,
                    )
                    for level, place in found
                ],
                ignore_conflicts=True,
            )
        return len(found), [
            f"{level.name} ({level.type}) : {place.latitude}, {place.longitude}, "
            f"« {place.names[0]} » dans {place.source}"
            for level, place in found
        ]


class ListMissingPositions(PositionsCommand):
    key = "localites-sans-position"
    title = "Localités sans position"
    description = (
        "Liste les localités qui n'ont pas de position et ce que les sources publiques "
        "en disent. Lecture seule : rien n'est modifié."
    )
    unit = "localité(s) sans position"
    read_only = True

    def run(self, target, options, write):
        lines = [
            f"{level.name} ({level.type}) : "
            + (match.reason or "trouvée, à enregistrer avec « Remplir les positions »")
            for level, match in self.get_missing(target)
        ]
        return len(lines), lines


COMMANDS = {
    command.key: command
    for command in [
        CompleteTasks(),
        CheckData(),
        RepairForms(),
        FillPositions(),
        ListMissingPositions(),
        ReopenTasks(),
        CreateTrainingAccounts(),
        DeleteTrainingAccounts(),
    ]
}
