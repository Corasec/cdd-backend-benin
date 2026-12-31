"""The maintenance commands of the dashboard.

A command gives its targets, usually agents, then treats them one by one. `run` computes
what has to be done and writes it only if `write` is true: the trial and the execution
follow the same path. It returns the number of changes and the lines to show.
"""

import re
from collections import Counter
from datetime import datetime

from django.contrib.auth.hashers import make_password
from django.utils.translation import gettext, gettext_lazy

from attachments.utils import is_optional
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
from dashboard.transfer import plan_correction, plan_transfer
from fieldwork import sync
from fieldwork.couchdb import AgentCopy, copy_forms, copy_levels
from fieldwork.models import AgentFile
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
    "total_tasks": gettext_lazy("nombre de tâches"),
    "phase_name": gettext_lazy("nom de la phase"),
    "activity_name": gettext_lazy("nom de l'étape"),
    "administrative_level_name": gettext_lazy("nom de la localité"),
    "form": gettext_lazy("formulaire"),
    "attachments": gettext_lazy("liste des pièces"),
    "support_attachments": gettext_lazy("pièces acceptées"),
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
        names = ", ".join(agent.username for agent in agents) or gettext("tous")
        return gettext("Agents : {names}").format(names=names)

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
            raise AgentError(gettext("Cet agent n'existe plus."))
        return agent


def level_names(assigned):
    return {str(level["id"]): level["name"] for level in assigned}


class CompleteTasks(AgentsCommand):
    key = "completer-taches"
    title = gettext_lazy("Compléter les tâches")
    description = gettext_lazy(
        "Crée les tâches qui manquent aux agents dans leurs localités, par exemple "
        "après l'ajout d'une tâche au processus. Le travail déjà fait est conservé."
    )
    action = gettext_lazy("Compléter les tâches")
    warning = gettext_lazy(
        "Une tâche existante mise à jour est renvoyée au téléphone de l'agent. S'il l'a "
        "aussi modifiée hors ligne, une seule des deux versions est gardée : préférer "
        "un moment où les agents ont envoyé leur travail."
    )
    form_class = forms.CompleteTasksForm

    def get_options(self, form):
        return {**super().get_options(form), "update": form.cleaned_data["update"]}

    def summary(self, form):
        tasks = ", ".join(t.name for t in form.cleaned_data["tasks"]) or gettext(
            "toutes"
        )
        update = gettext("oui") if form.cleaned_data["update"] else gettext("non")
        return gettext(
            "{summary} ; tâches : {tasks} ; mise à jour des tâches existantes : {update}"
        ).format(summary=super().summary(form), tasks=tasks, update=update)

    def run(self, target, options, write):
        agent = self.get_agent(target)
        assigned = get_agent_doc(agent).get("administrative_levels") or []
        tasks = Task.objects.all()
        if options["tasks"]:
            tasks = tasks.filter(pk__in=options["tasks"])
        plan = plan_tasks(agent, assigned, tasks, update=options["update"])
        names = level_names(assigned)
        lines = [
            gettext("{value} : créer « {name} »").format(
                value=names[str(doc["administrative_level_id"])], name=doc["name"]
            )
            for doc in plan.new_tasks
        ]
        for doc, values in plan.changed:
            level = names.get(str(doc.get("administrative_level_id")), "")
            fields = ", ".join(str(FIELD_NAMES.get(field, field)) for field in values)
            lines.append(
                gettext("{level} : mettre à jour « {name} » ({fields})").format(
                    level=level, name=doc["name"], fields=fields
                )
            )
        if write:
            plan.write()
            sync.refresh_agent(agent)
        return len(lines), lines


def missing_files(task, absent=True):
    """The files of a completed task that the server never received.

    `absent`: also the required files which were never added.
    """
    files = []
    for attachment in task.get("attachments") or []:
        file = (attachment or {}).get("attachment")
        uri = file.get("uri") if isinstance(file, dict) else None
        files.append(((attachment or {}).get("name"), uri))
    # the app 1.0.0 sometimes repeats a file: one empty line does not mean it is absent
    added = {name for name, uri in files if uri}
    missing = []
    for name, uri in dict.fromkeys(files):
        if uri:
            is_missing = uri.startswith("file:")
        else:
            is_missing = absent and name not in added and not is_optional(name)
        if is_missing:
            name = name or gettext("pièce")
            reason = gettext("restée sur le téléphone") if uri else gettext("absente")
            missing.append(f"{name} ({reason})")
    return missing


class ReopenTasks(AgentsCommand):
    key = "rouvrir-taches"
    title = gettext_lazy("Rouvrir les tâches sans pièce envoyée")
    description = gettext_lazy(
        "Remet « non terminée » une tâche terminée dont une pièce jointe est restée sur le "
        "téléphone. Les réponses et les pièces reçues sont conservées."
    )
    action = gettext_lazy("Rouvrir ces tâches")
    warning = gettext_lazy(
        "Le pourcentage des agents concernés va baisser, et ils devront terminer ces "
        "tâches à nouveau. À faire quand les agents ont envoyé leur travail, et après "
        "les avoir prévenus."
    )
    unit = gettext_lazy("tâche(s) à rouvrir")
    form_class = forms.ReopenTasksForm
    dangerous = True

    def get_options(self, form):
        return {**super().get_options(form), "absent": form.cleaned_data["absent"]}

    def summary(self, form):
        tasks = ", ".join(t.name for t in form.cleaned_data["tasks"]) or gettext(
            "aucune"
        )
        absent = gettext("oui") if form.cleaned_data["absent"] else gettext("non")
        return gettext(
            "{summary} ; tâches exclues : {tasks} ; pièces jamais jointes : {absent}"
        ).format(summary=super().summary(form), tasks=tasks, absent=absent)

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
            sync.refresh_agent(agent)
        return len(lines), lines


def check_forms():
    """The defects of the forms, corrected by a command or not."""
    for task in find_documents(NoSQLClient().get_db("process_design"), ["task"]):
        _, fixes, remarks = repair_form(task.get("form"))
        if fixes:
            yield (
                gettext(
                    "« {name} » : {count} défaut(s) d'affichage, voir « Corriger les formulaires des tâches »"
                ).format(name=task["name"], count=len(fixes))
            )
        for remark in remarks:
            yield f"« {task['name']} » : {remark}"


class CheckData(Command):
    key = "verifier-donnees"
    title = gettext_lazy("Vérifier les données")
    description = gettext_lazy(
        "Compare le processus et les comptes des agents entre MySQL et CouchDB, et "
        "contrôle les formulaires des tâches. "
        "Lecture seule : rien n'est modifié."
    )
    unit = gettext_lazy("différence(s)")
    read_only = True

    def targets(self, options):
        return [
            ["process", gettext("Projets, phases, étapes et tâches")],
            ["forms", gettext("Formulaires des tâches")],
            ["agents", gettext("Comptes et bases des agents")],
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
    title = gettext_lazy("Corriger les formulaires des tâches")
    description = gettext_lazy(
        "Corrige l'affichage des formulaires sur le téléphone : « undefined » après un "
        "libellé, « (optional) » en anglais, libellés jamais affichés dans les listes. Seul le formulaire change : "
        "les réponses, les pièces et l'état des tâches sont conservés."
    )
    action = gettext_lazy("Corriger ces formulaires")
    warning = gettext_lazy(
        "Chaque tâche corrigée est renvoyée au téléphone de l'agent. S'il l'a aussi "
        "modifiée hors ligne, une seule des deux versions est gardée : préférer un "
        "moment où les agents ont envoyé leur travail."
    )
    unit = gettext_lazy("formulaire(s) à corriger")
    form_class = forms.RepairFormsForm

    MODELS = "models"

    def get_options(self, form):
        return dict(form.cleaned_data)

    def summary(self, form):
        scopes = dict(form.fields["scope"].choices)
        completed = gettext("oui") if form.cleaned_data["completed"] else gettext("non")
        return gettext("{value} ; tâches terminées : {completed}").format(
            value=scopes[form.cleaned_data["scope"]], completed=completed
        )

    def targets(self, options):
        agents, models = Facilitator.objects.all(), []
        if options["scope"] == forms.RepairFormsForm.TEST:
            agents = agents.exclude(pk__in=statistics.real_agents().values("pk"))
        else:
            models = [[self.MODELS, gettext("Modèles des tâches")]]
        return models + [
            [agent.pk, f"{agent.username} ({agent.role})"]
            for agent in agents.order_by("username")
        ]

    def run(self, target, options, write):
        if target == self.MODELS:
            return self.repair_models(write)
        agent = Facilitator.objects.filter(pk=target).first()
        if agent is None:
            raise AgentError(gettext("Cet agent n'existe plus."))
        in_detail = options["scope"] == forms.RepairFormsForm.TEST
        db = NoSQLClient().get_db(agent.no_sql_db_name)
        changed, lines = [], []
        for task in find_documents(db, ["task"]):
            if task.get("completed") and not options["completed"]:
                continue
            form, fixes, _ = repair_form(task.get("form"))
            if fixes:
                changed.append((task, {"form": form}))
                text = (
                    " ; ".join(fixes)
                    if in_detail
                    else gettext("{count} correction(s)").format(count=len(fixes))
                )
                level = task.get("administrative_level_name")
                lines.append(f"{level} : « {task['name']} », {text}")
        if write:
            TaskPlan(db, [], changed).write()
            sync.refresh_agent(agent)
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
                lines.append(
                    gettext("« {task} » dans MySQL : {names}").format(
                        task=task.name, names=" ; ".join(fixes)
                    )
                )
        if write:
            TaskPlan(db, [], changed).write()
            # not save(): it would also write the whole document
            Task.objects.bulk_update(rows, ["form"])
            sync.refresh_forms()
        return len(lines), lines


class CreateTrainingAccounts(Command):
    key = "creer-comptes-formation"
    title = gettext_lazy("Créer des comptes de formation")
    description = gettext_lazy(
        "Crée des comptes d'essai avec le rôle et les localités d'un agent existant, "
        "sans son travail. Ils ne comptent pas dans les statistiques."
    )
    action = gettext_lazy("Créer ces comptes")
    unit = gettext_lazy("compte(s) à créer")
    form_class = forms.TrainingAccountsForm

    def get_options(self, form):
        return {
            "model": form.cleaned_data["model"].pk,
            "number": form.cleaned_data["number"],
            "password_hash": make_password(form.cleaned_data["password"]),
        }

    def summary(self, form):
        return gettext("Sur le modèle de {username}").format(
            username=form.cleaned_data["model"].username
        )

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
            raise AgentError(gettext("L'agent choisi comme modèle n'existe plus."))
        if Facilitator.objects.filter(username=target).exists():
            raise AgentError(gettext("Ce nom d'utilisateur est déjà utilisé."))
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
        return 1, [
            gettext("{target} : rôle {role}, {levels} localité(s)").format(
                target=target, role=model.role, levels=levels
            )
        ]


class DeleteTrainingAccounts(Command):
    key = "supprimer-comptes-formation"
    title = gettext_lazy("Supprimer des comptes de formation")
    description = gettext_lazy(
        "Supprime les comptes de formation choisis et toutes leurs données. "
        "Les vrais agents ne sont pas proposés."
    )
    action = gettext_lazy("Supprimer définitivement")
    warning = gettext_lazy(
        "La suppression est définitive : les données ne peuvent pas être reprises."
    )
    unit = gettext_lazy("compte(s) à supprimer")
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
            raise AgentError(gettext("Ce compte de formation n'existe plus."))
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
                raise AgentError(gettext("CouchDB n'a pas tout supprimé."))
            agent.delete()
            statistics.forget_agent(name)
        return 1, [
            gettext("{agent} : {value} tâche(s), dont {value2} commencée(s)").format(
                agent=agent.username, value=sum(count.values()), value2=count[True]
            )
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
            raise AgentError(gettext("Cette commune n'existe plus."))
        matches = places.match_commune(levels[target], levels)
        known = set(
            LevelPosition.objects.filter(
                level_id__in=[level.id for level, _ in matches]
            ).values_list("level_id", flat=True)
        )
        return [(level, match) for level, match in matches if level.id not in known]


class FillPositions(PositionsCommand):
    key = "remplir-positions"
    title = gettext_lazy("Remplir les positions des localités")
    description = gettext_lazy(
        "Cherche les communes, arrondissements et villages dans des sources publiques "
        "(GeoNames et OpenStreetMap, déjà dans l'application) et enregistre une position "
        "approximative quand le lieu est sûr. Une position déjà connue ne change pas."
    )
    action = gettext_lazy("Enregistrer ces positions")
    unit = gettext_lazy("position(s) trouvée(s)")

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
            gettext(
                "{level} ({type}) : {latitude}, {longitude}, « {value} » dans {source}"
            ).format(
                level=level.name,
                type=gettext(level.type),
                latitude=place.latitude,
                longitude=place.longitude,
                value=place.names[0],
                source=place.source,
            )
            for level, place in found
        ]


class ListMissingPositions(PositionsCommand):
    key = "localites-sans-position"
    title = gettext_lazy("Localités sans position")
    description = gettext_lazy(
        "Liste les localités qui n'ont pas de position et ce que les sources publiques "
        "en disent. Lecture seule : rien n'est modifié."
    )
    unit = gettext_lazy("localité(s) sans position")
    read_only = True

    def run(self, target, options, write):
        lines = [
            f"{level.name} ({gettext(level.type)}) : "
            + (
                match.reason
                or gettext("trouvée, à enregistrer avec « Remplir les positions »")
            )
            for level, match in self.get_missing(target)
        ]
        return len(lines), lines


class TransferLevel(Command):
    key = "transferer-localite"
    title = gettext_lazy("Transférer une localité")
    description = gettext_lazy(
        "Donne une localité d'un agent à un autre avec le travail déjà fait : réponses, "
        "pièces envoyées, tâches terminées et dates. Si le nouvel agent a déjà la "
        "localité, les tâches qu'il a commencées ne changent pas. Rien n'est effacé chez "
        "l'ancien agent."
    )
    action = gettext_lazy("Transférer la localité")
    warning = gettext_lazy(
        "Le travail que l'ancien agent n'a pas encore synchronisé ne sera pas repris, "
        "et il ne pourra plus envoyer de pièces pour cette localité. Appelez-le avant."
    )
    form_class = forms.TransferLevelForm

    def get_options(self, form):
        data = form.cleaned_data
        return {
            "source": data["source"].pk,
            "target": data["target"].pk,
            "level": data["level"],
            "without_files": data["without_files"],
        }

    def summary(self, form):
        return self.get_label(form.cleaned_data["source"], form.cleaned_data["target"])

    @staticmethod
    def get_label(source, target):
        return gettext("De {source} à {target}").format(
            source=source.username, target=target.username
        )

    def targets(self, options):
        levels = statistics.get_levels()
        return [[options["level"], levels.full_name(levels[options["level"]])]]

    def run(self, target, options, write):
        agents = Facilitator.objects.in_bulk([options["source"], options["target"]])
        if len(agents) < 2:
            raise AgentError(gettext("Cet agent n'existe plus."))
        transfer = plan_transfer(
            agents[options["source"]],
            agents[options["target"]],
            target,
            options["without_files"],
        )
        if write:
            transfer.write()
        return transfer.count, transfer.lines


class CorrectLevel(Command):
    key = "corriger-localite"
    title = gettext_lazy("Corriger une localité mal attribuée")
    description = gettext_lazy(
        "Pour un agent qui a reçu une localité à la place d'une autre, souvent du même "
        "nom. Son travail passe sous la bonne localité : réponses, pièces et dates sont "
        "gardées. Demandez-lui d'abord où il a réellement travaillé."
    )
    action = gettext_lazy("Corriger la localité")
    warning = gettext_lazy(
        "Ces tâches seront renvoyées au téléphone de l'agent. Demandez-lui de "
        "synchroniser juste avant, puis de ne pas les modifier jusqu'à la "
        "synchronisation suivante : sinon une des deux versions serait perdue."
    )
    form_class = forms.CorrectLevelForm

    def get_options(self, form):
        data = form.cleaned_data
        return {
            "agent": data["agent"].pk,
            "wrong": data["wrong"],
            "right": data["right"],
        }

    def summary(self, form):
        levels = statistics.get_levels()
        wrong, right = (
            levels.full_name(levels[form.cleaned_data[name]])
            for name in ("wrong", "right")
        )
        return gettext("{agent} : {wrong} remplacée par {right}").format(
            agent=form.cleaned_data["agent"].username, wrong=wrong, right=right
        )

    def targets(self, options):
        agents = Facilitator.objects.filter(pk=options["agent"])
        return [[agent.pk, agent.username] for agent in agents]

    def run(self, target, options, write):
        agent = Facilitator.objects.filter(pk=target).first()
        if agent is None:
            raise AgentError(gettext("Cet agent n'existe plus."))
        correction = plan_correction(agent, options["wrong"], options["right"])
        if write:
            correction.write()
        return correction.count, correction.lines


class CopyWork(Command):
    key = "copier-couchdb"
    title = gettext_lazy("Copier le travail des agents dans MySQL")
    description = gettext_lazy(
        "Prépare la sortie de CouchDB : copie les localités, les formulaires, les tâches, "
        "les réponses et la liste des pièces. Signale aussi le travail reçu que le site "
        "ne montre pas. Rien n'est modifié dans CouchDB ni sur les téléphones."
    )
    action = gettext_lazy("Copier dans MySQL")
    unit = gettext_lazy("élément(s) à copier")

    LEVELS, FORMS = "levels", "forms"

    def targets(self, options):
        return [
            [self.LEVELS, gettext("Localités")],
            [self.FORMS, gettext("Formulaires")],
        ] + [
            [agent.pk, f"{agent.username} ({agent.role})"]
            for agent in Facilitator.objects.order_by("username")
        ]

    def run(self, target, options, write):
        if target == self.LEVELS:
            new, changed = copy_levels(write)
            text = gettext("{new} nouvelle(s), {changed} modifiée(s)")
            return new + changed, [text.format(new=new, changed=changed)]
        if target == self.FORMS:
            names = copy_forms(write)
            return len(names), [f"« {name} »" for name in names]
        agent = Facilitator.objects.filter(pk=target).first()
        if agent is None:
            raise AgentError(gettext("Cet agent n'existe plus."))
        copy = sync.copy_agent(agent) if write else AgentCopy(agent)
        return copy.changes, self.describe(copy)

    def describe(self, copy):
        lines = [
            gettext(
                "Tâches : {new} nouvelle(s), {changed} modifiée(s), {removed} retirée(s) "
                "de CouchDB. Pièces : {received} reçue(s), {phone} sur le téléphone."
            ).format(
                new=len(copy.new),
                changed=len(copy.changed),
                removed=len(copy.removed),
                received=copy.count[AgentFile.RECEIVED],
                phone=copy.count[AgentFile.PHONE],
            )
        ]
        for name in copy.unknown:
            lines.append(
                gettext("Non copiée, absente du processus : « {name} »").format(
                    name=name
                )
            )
        if copy.to_review:
            levels = statistics.get_levels()
            names = dict(Task.objects.values_list("pk", "name"))
            for (level_id, task_id), missing in copy.to_review.items():
                level = levels.get(level_id)
                parts = list(missing.get("files", []))
                if missing.get("answers"):
                    parts.append(
                        gettext("{count} réponse(s)").format(
                            count=len(missing["answers"])
                        )
                    )
                if missing.get("completed"):
                    parts.append(gettext("tâche terminée"))
                lines.append(
                    gettext("À examiner, {level} : « {name} », {parts}").format(
                        level=level.name if level else level_id,
                        name=names[task_id],
                        parts=", ".join(parts),
                    )
                )
        return lines


COMMANDS = {
    command.key: command
    for command in [
        TransferLevel(),
        CorrectLevel(),
        CompleteTasks(),
        CheckData(),
        RepairForms(),
        FillPositions(),
        ListMissingPositions(),
        CopyWork(),
        ReopenTasks(),
        CreateTrainingAccounts(),
        DeleteTrainingAccounts(),
    ]
}
