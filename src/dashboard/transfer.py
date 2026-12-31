"""Give a locality of an agent to another one, or correct one given by mistake.

In a transfer, nothing is removed from the database of the first agent: the locality is only taken out
of its list. The new agent never loses its own work.
"""

from collections import Counter
from typing import NamedTuple

from django.utils.translation import gettext

from dashboard import statistics
from dashboard.agents import (
    AgentError,
    TaskPlan,
    find_documents,
    get_agent_doc,
    is_started,
    plan_tasks,
    save_documents,
    with_parents,
    working_level_ids,
)
from dashboard.coverage import find_namesake
from no_sql_client import NoSQLClient
from process_manager.attachments import has_file, merge_attachments


class Transfer(NamedTuple):
    """What has to be written. Nothing is written before `write`."""

    source: object
    target: object
    plan: TaskPlan
    source_doc: dict
    target_doc: dict
    source_levels: list
    target_levels: list
    taken: int
    lines: list

    @property
    def count(self):
        return self.taken + 1  # the locality itself

    def write(self):
        # in this order, a failure leaves the locality to both agents, never to nobody:
        # the transfer can be started again
        self.plan.write()
        nsc = NoSQLClient()
        for agent, doc, levels in [
            (self.target, self.target_doc, self.target_levels),
            (self.source, self.source_doc, self.source_levels),
        ]:
            save_documents(
                nsc.get_db(agent.no_sql_db_name),
                [{**doc, "administrative_levels": levels}],
            )
            statistics.forget_agent(agent.no_sql_db_name)


def plan_transfer(source, target, level_id, without_files=False):
    levels = statistics.get_levels()
    level = levels.get(level_id)
    source_doc, target_doc = get_agent_doc(source), get_agent_doc(target)
    if level is None or level.id not in working_level_ids(
        source.role, source_doc.get("administrative_levels") or []
    ):
        raise AgentError(gettext("Cette localité n'est plus confiée à cet agent."))
    if source.pk == target.pk or source.role != target.role:
        raise AgentError(gettext("Choisissez un autre agent, avec le même rôle."))
    for agent, doc in [(source, source_doc), (target, target_doc)]:
        check_namesake(agent, doc, level, levels)

    work = tasks_of(source, level)
    not_sent = {
        task["name"]: count
        for task in work.values()
        if (count := sum(map(statistics.is_not_sent, task.get("attachments") or [])))
    }
    if not_sent and not without_files:
        raise AgentError(
            gettext(
                "{n} pièce(s) jamais envoyée(s) par {agent} dans cette localité. "
                "Demandez-lui de les envoyer, ou refaites un essai avec « Continuer "
                "sans les pièces non envoyées »."
            ).format(n=sum(not_sent.values()), agent=source.username)
        )

    plan = plan_tasks(target, [{"id": level.id, "name": level.name}])
    already_there = level.id in statistics.assigned_level_ids(target_doc)
    own = tasks_of(target, level)
    docs = {**{doc["sql_id"]: doc for doc in plan.new_tasks}, **own}
    values, kept, unknown = {}, [], []
    for sql_id, task in work.items():
        doc = docs.get(sql_id)
        if not is_started(task):
            continue
        if doc is None:
            unknown.append(task["name"])
        # a copy left by a former stay in the locality can be older than the work
        elif is_started(doc) and (already_there or is_later(doc, task)):
            kept.append(task["name"])
        else:
            values[sql_id] = take_work(doc, task)
    apply(plan, docs, own, values)
    count_completed_tasks(plan, target, level, docs, values)

    source_levels = without_level(source, source_doc, level, levels)
    lines = describe(source, target, work, values, kept, unknown, not_sent)
    if not source_levels:
        lines.append(
            gettext("{agent} n'aura plus aucune localité.").format(
                agent=source.username
            )
        )
    return Transfer(
        source,
        target,
        plan,
        source_doc,
        target_doc,
        source_levels,
        with_level(target_doc, level),
        len(values),
        lines,
    )


def check_namesake(agent, doc, level, levels):
    """The work of an agent sent to the wrong place must not be mixed with another."""
    ids = statistics.assigned_level_ids(doc)
    namesake = find_namesake(level, ids, levels) if level.id in ids else None
    if namesake:
        raise AgentError(
            gettext(
                "{agent} semble avoir reçu {level} par erreur, à la place de "
                "{namesake} : ce n'est pas le même travail. Utilisez d'abord « Corriger "
                "une localité mal attribuée »."
            ).format(
                agent=agent.username,
                level=levels.full_name(level),
                namesake=levels.full_name(namesake),
            )
        )


def tasks_of(agent, level):
    """{Task.id: document} of the tasks of the locality."""
    db = NoSQLClient().get_db(agent.no_sql_db_name)
    tasks = {}
    for doc in find_documents(db, ["task"]):
        if str(doc.get("administrative_level_id")) == level.id:
            current = tasks.get(doc.get("sql_id"))
            if current is None or is_started(doc) and not is_started(current):
                tasks[doc.get("sql_id")] = doc
    return tasks


def is_later(doc, other):
    first, second = (statistics.parse_date(d.get("last_updated")) for d in (doc, other))
    return bool(first and (second is None or first > second))


def take_work(doc, task):
    """The fields of `task` written by the agent, for the document of the new agent."""
    sent = [
        a
        for a in task.get("attachments") or []
        if a and has_file(a) and not statistics.is_not_sent(a)
    ]
    uris = {a["attachment"]["uri"] for a in sent}
    own = [a for a in doc.get("attachments") or [] if a]
    # the files of the new agent are kept too, after the ones of the work taken
    files = sent + [
        a for a in own if has_file(a) and a["attachment"]["uri"] not in uris
    ]
    return {
        "form_response": task.get("form_response"),
        "completed": bool(task.get("completed")),
        "completed_date": task.get("completed_date"),
        "last_updated": task.get("last_updated"),
        "attachments": merge_attachments(
            [{**a, "attachment": None} for a in own], files
        ),
    }


def apply(plan, docs, own, values):
    for sql_id, new_values in values.items():
        if sql_id in own:
            plan.changed.append((docs[sql_id], new_values))
        else:
            docs[sql_id].update(new_values)


def count_completed_tasks(plan, target, level, docs, values):
    """The app shows the number saved in each activity."""
    completed = Counter(
        doc.get("activity_id")
        for sql_id, doc in docs.items()
        if values.get(sql_id, doc).get("completed")
    )
    for doc in plan.new:
        if doc["type"] == "activity":
            doc["completed_tasks"] = completed[doc["_id"]]
    touched = {docs[sql_id].get("activity_id") for sql_id in values}
    db = NoSQLClient().get_db(target.no_sql_db_name)
    for doc in find_documents(db, ["activity"]):
        number = completed[doc["_id"]]
        if doc["_id"] in touched and doc.get("completed_tasks") != number:
            plan.changed.append((doc, {"completed_tasks": number}))


def without_level(agent, doc, level, levels):
    """The localities left to the agent: the parents without any locality go too."""
    left = [lv for lv in doc["administrative_levels"] if str(lv["id"]) != level.id]
    useful = {
        parent.id
        for id in working_level_ids(agent.role, left)
        for parent in levels.path(id)
    }
    above = {parent.id for parent in levels.path(level.id)}
    return [lv for lv in left if str(lv["id"]) not in above - useful]


def with_level(doc, level):
    assigned = doc.get("administrative_levels") or []
    ids = {str(lv["id"]) for lv in assigned}
    return assigned + [lv for lv in with_parents([level.id]) if lv["id"] not in ids]


def describe(source, target, work, values, kept, unknown, not_sent):
    lines = [
        describe_last_work(source, work.values()),
        gettext("{n} tâche(s) reprise(s), dont {done} terminée(s)").format(
            n=len(values), done=sum(1 for v in values.values() if v["completed"])
        ),
    ]
    lines += [
        gettext("Déjà commencée par {agent}, gardée telle quelle : {task}").format(
            agent=target.username, task=name
        )
        for name in kept
    ]
    lines += [
        gettext("Absente du processus, non reprise : {task}").format(task=name)
        for name in unknown
    ]
    lines += [
        gettext("{n} pièce(s) non envoyée(s), à refaire : {task}").format(
            n=count, task=name
        )
        for name, count in not_sent.items()
    ]
    return lines


def describe_last_work(agent, tasks):
    dates = [statistics.parse_date(task.get("last_updated")) for task in tasks]
    last = max(filter(None, dates), default=None)
    return gettext(
        "Dernier travail reçu de {agent} dans cette localité : {day}"
    ).format(agent=agent.username, day=f"{last:%d/%m/%Y}" if last else "-")


class Correction(NamedTuple):
    """The documents to move to the right locality. Nothing is written before `write`."""

    agent: object
    agent_doc: dict
    levels: list
    changed: list  # documents, with the right locality
    lines: list

    @property
    def count(self):
        return sum(1 for doc in self.changed if doc["type"] == "task") + 1

    def write(self):
        db = NoSQLClient().get_db(self.agent.no_sql_db_name)
        # after a failure, the correction can be started again: it moves what is left
        save_documents(db, self.changed)
        save_documents(db, [{**self.agent_doc, "administrative_levels": self.levels}])
        statistics.forget_agent(self.agent.no_sql_db_name)


def plan_correction(agent, wrong_id, right_id):
    """The agent worked in `right_id`, but the work is saved under `wrong_id`.

    The documents keep their ids: the answers, the dates and the files still on the
    phone stay where the app looks for them.
    """
    levels = statistics.get_levels()
    wrong, right = levels.get(wrong_id), levels.get(right_id)
    if wrong is None or right is None:
        raise AgentError(gettext("Une localité n'existe plus."))
    agent_doc = get_agent_doc(agent)
    assigned = statistics.assigned_level_ids(agent_doc)
    # both conditions fail for a former locality of the agent, kept in its database
    if wrong.id not in assigned and right.id not in assigned:
        raise AgentError(gettext("Cette localité n'est plus confiée à cet agent."))
    check_nobody_else(agent, right)

    db = NoSQLClient().get_db(agent.no_sql_db_name)
    docs = find_documents(db, ["phase", "activity", "task"])
    places = {
        id: [doc for doc in docs if str(doc.get("administrative_level_id")) == id]
        for id in (wrong.id, right.id)
    }
    if not places[wrong.id]:
        raise AgentError(gettext("Cet agent n'a aucune tâche dans cette localité."))
    keys = [
        {(doc["type"], doc.get("sql_id")) for doc in places[id]}
        for id in (wrong.id, right.id)
    ]
    if keys[0] & keys[1]:
        raise AgentError(
            gettext(
                "Cet agent a déjà des tâches dans {level} : les deux travaux ne peuvent "
                "pas être réunis."
            ).format(level=levels.full_name(right))
        )

    changed = []
    for doc in places[wrong.id]:
        doc = {**doc, "administrative_level_id": right.id}
        if "administrative_level_name" in doc:
            doc["administrative_level_name"] = right.name
        changed.append(doc)
    left = without_level(agent, agent_doc, wrong, levels)
    tasks = [doc for doc in changed if doc["type"] == "task"]
    lines = [
        describe_last_work(agent, tasks),
        gettext(
            "{n} tâche(s) passent de {wrong} à {right}, dont {done} terminée(s)"
        ).format(
            n=len(tasks),
            wrong=levels.full_name(wrong),
            right=levels.full_name(right),
            done=sum(1 for task in tasks if task.get("completed")),
        ),
    ]
    not_sent = sum(
        statistics.is_not_sent(file)
        for task in tasks
        for file in task.get("attachments") or []
    )
    if not_sent:
        lines.append(
            gettext(
                "{n} pièce(s) encore sur le téléphone : l'agent pourra toujours les "
                "envoyer."
            ).format(n=not_sent)
        )
    return Correction(
        agent,
        agent_doc,
        with_level({"administrative_levels": left}, right),
        changed,
        lines,
    )


def check_nobody_else(agent, level):
    others = [
        other
        for other in statistics.real_agents().filter(role=agent.role)
        if other.pk != agent.pk
    ]
    data = statistics.get_agents_data(others)
    for other in others:
        if level.id in data[other.no_sql_db_name].level_ids:
            raise AgentError(
                gettext(
                    "{level} est déjà confiée à {agent} : vérifiez d'abord qui y "
                    "travaille."
                ).format(level=level.name, agent=other.username)
            )
