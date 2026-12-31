"""Creation and changes of the agents: SQL account, CouchDB account and documents.

The database of an agent holds its own document (`facilitator`), then for each locality
where its role works, a copy of the phases, activities and tasks of `process_design`.
The mobile app 1.0.0 reads these documents: their shape must not change.
"""

import logging
import uuid
from typing import NamedTuple

from django.contrib.auth.hashers import make_password
from django.utils.translation import gettext

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE, AGENT_ROLE
from dashboard import statistics
from fieldwork import sync
from no_sql_client import NoSQLClient
from process_manager.attachments import merge_attachments
from process_manager.models import Activity, Task

MAX_DOCUMENTS = 1_000_000  # without a limit, CouchDB returns 25 documents
logger = logging.getLogger(__name__)

# where each role works
LEVEL_OF_ROLE = {
    AGENT_ROLE.FC: ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
    AGENT_ROLE.SC: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    AGENT_ROLE.FT: ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    AGENT_ROLE.FGB: ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
    AGENT_ROLE.ACSDCC: ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT,
}
PROCESS_TYPES = ["project", "phase", "activity", "task"]


class AgentError(Exception):
    """The message is shown to the user."""


def with_parents(level_ids):
    """The localities as saved in the document of an agent, the largest first."""
    levels = statistics.get_levels()
    order = list(ADMINISTRATIVE_LEVEL_TYPE.values)
    found = {
        level.id: level
        for id in level_ids
        for level in levels.path(id)
        if level.type in order
    }
    return [
        {"name": level.name, "id": level.id}
        for level in sorted(found.values(), key=lambda lv: order.index(lv.type))
    ]


def working_level_ids(role, assigned):
    """Ids of the localities where the role works, among [{"id", "name"}]."""
    levels = statistics.get_levels()
    return [
        level["id"]
        for level in assigned
        if str(level["id"]) in levels
        and levels[str(level["id"])].type == LEVEL_OF_ROLE.get(role)
    ]


def find_documents(db, types):
    return db.get_query_result(
        {"type": {"$in": types}},
        raw_result=True,
        limit=MAX_DOCUMENTS,
    )["docs"]


def save_documents(db, docs):
    """Write the documents in one request."""
    errors = [row for row in db.bulk_docs(docs) if row.get("error")] if docs else []
    if errors:
        logger.error("CouchDB: %s documents not written, %s", len(errors), errors[0])
        raise AgentError(gettext("Certaines tâches n'ont pas pu être enregistrées."))


class TaskPlan(NamedTuple):
    """What an agent lacks. Nothing is written before `write`."""

    db: object
    new: list
    changed: list  # (document, new values)

    @property
    def new_tasks(self):
        return [doc for doc in self.new if doc["type"] == "task"]

    def write(self):
        save_documents(
            self.db, self.new + [{**doc, **values} for doc, values in self.changed]
        )


def _process_values(model):
    """The values of the process copied in the documents of the agents."""
    values = {
        "name": model.name,
        "description": model.description,
        "order": model.order,
        "sql_id": model.pk,
    }
    if isinstance(model, Activity):
        values["total_tasks"] = model.total_tasks
    return values


def plan_tasks(agent, assigned, tasks=None, update=False):
    """Compare the documents of the agent with the process, without writing anything.

    `assigned`: localities [{"id", "name"}]. `tasks`: only these tasks. `update`: also
    give the existing documents the current names, forms and lists of files; the work
    of the agent (answers, files, completion, dates) is always kept.
    """
    nsc = NoSQLClient()
    db = nsc.get_db(agent.no_sql_db_name)
    design = {
        doc["_id"]: doc
        for doc in find_documents(nsc.get_db("process_design"), PROCESS_TYPES)
    }
    existing, without_sql_id, projects = {}, {}, set()
    for doc in find_documents(db, PROCESS_TYPES):
        if doc["type"] == "project":
            projects.add(doc["_id"])
            continue
        parent = {"task": "activity_id", "activity": "phase_id"}.get(doc["type"])
        place = (doc["type"], doc.get("administrative_level_id"), doc.get(parent))
        # old documents have no sql_id: they are recognised by their position
        if doc.get("sql_id"):
            existing.setdefault((*place, doc["sql_id"]), doc)
        else:
            without_sql_id.setdefault((*place, doc.get("order")), doc)

    new, changed, seen = [], [], set()

    def add(model, level, parent_id=None, values=None, **fields):
        """The copy of `model` for this locality, planned if it is missing."""
        source = design[model.couch_id]
        place = (source["type"], level["id"], parent_id)
        key = (*place, model.pk)
        if key not in existing and (*place, model.order) in without_sql_id:
            existing[key] = without_sql_id[(*place, model.order)]
        if key not in existing:
            doc = {k: v for k, v in source.items() if k not in ("_id", "_rev")}
            doc.update(
                _id=uuid.uuid4().hex,
                administrative_level_id=level["id"],
                sql_id=model.pk,
                **fields,
            )
            new.append(doc)
            existing[key] = doc
        elif update and "_rev" in existing[key] and key not in seen:
            doc = existing[key]
            values = {**_process_values(model), **(values(doc) if values else {})}
            values = {k: v for k, v in values.items() if doc.get(k) != v}
            # an unchanged document is not written: it would be sent again to the phone
            # and could conflict with the work done offline
            if values:
                changed.append((doc, values))
        seen.add(key)
        return existing[key]["_id"]

    working = set(working_level_ids(agent.role, assigned))
    if tasks is None:
        tasks = Task.objects.all()
    tasks = list(
        tasks.filter(manager_role=agent.role)
        .select_related("project", "phase", "activity")
        .order_by("phase__order", "activity__order", "order")
    )
    try:
        for level in assigned:
            if level["id"] not in working:
                continue
            for task in tasks:
                project_id = task.project.couch_id
                if project_id not in projects:
                    # the project keeps its id in the databases of the agents
                    project = {**design[project_id]}
                    project.pop("_rev", None)
                    new.append(project)
                    projects.add(project_id)
                phase_id = add(task.phase, level, project_id=project_id)
                activity_id = add(
                    task.activity,
                    level,
                    phase_id,
                    project_id=project_id,
                    phase_id=phase_id,
                )
                model = design[task.couch_id]

                def task_values(doc, task=task, level=level, model=model):
                    return {
                        "phase_name": task.phase.name,
                        "activity_name": task.activity.name,
                        "administrative_level_name": level["name"],
                        "form": task.form or model.get("form") or doc.get("form"),
                        "support_attachments": model.get("support_attachments"),
                        "attachments": merge_attachments(
                            model.get("attachments"), doc.get("attachments")
                        ),
                    }

                add(
                    task,
                    level,
                    activity_id,
                    task_values,
                    project_id=project_id,
                    phase_id=phase_id,
                    activity_id=activity_id,
                    administrative_level_name=level["name"],
                    completed_date=None,
                    last_updated=None,
                    attachments=merge_attachments(model.get("attachments"), []),
                )
    except KeyError as error:
        logger.error("CouchDB: %s missing in process_design", error)
        raise AgentError(
            gettext("Le modèle des tâches est incomplet dans CouchDB.")
        ) from error
    return TaskPlan(db, new, changed)


def create_tasks(agent, assigned):
    """Create the missing tasks of these localities. Returns their number."""
    plan = plan_tasks(agent, assigned)
    plan.write()
    return len(plan.new_tasks)


def get_agent_doc(agent):
    docs = find_documents(NoSQLClient().get_db(agent.no_sql_db_name), ["facilitator"])
    if not docs:
        raise AgentError(gettext("La fiche de cet agent est absente de CouchDB."))
    return docs[0]


def full_name(data):
    return f"{data['sex']} {data['name']}" if data.get("sex") else data["name"]


def create_agent(data, training_mode=False):
    """Create an agent ready to use. Nothing is left when a step fails.

    `data`: username, password (or password_hash), role, name, sex, phone, email and
    administrative_levels ([{"id", "name"}], parents included).
    """
    agent = Facilitator(
        username=data["username"],
        password=data.get("password_hash") or make_password(data["password"]),
        active=True,
        training_mode=training_mode,
        role=data["role"],
        fullname=full_name(data),
    )
    agent.save()
    try:
        nsc = NoSQLClient()
        nsc.create_document(
            nsc.get_db(agent.no_sql_db_name),
            {
                "name": data["name"],
                "email": data["email"],
                "phone": data["phone"],
                "sex": data["sex"],
                "role": data["role"],
                "administrative_levels": data["administrative_levels"],
                "type": "facilitator",
            },
        )
        create_tasks(agent, data["administrative_levels"])
        sync.refresh_agent(agent)
    except Exception:
        agent.delete(no_sql_db=agent.no_sql_db_name)
        raise
    return agent


def is_started(task):
    return bool(
        task.get("completed")
        or task.get("form_response")
        or statistics.parse_date(task.get("last_updated"))
        or any((a or {}).get("attachment") for a in task.get("attachments") or [])
    )


def has_started(agent):
    """True if the agent worked on a task, even of a locality it no longer has."""
    db = NoSQLClient().get_db(agent.no_sql_db_name)
    return any(is_started(task) for task in find_documents(db, ["task"]))


def _remove_untouched_tasks(agent):
    """Remove the tasks of the previous role, when the agent worked on none."""
    db = NoSQLClient().get_db(agent.no_sql_db_name)
    docs = find_documents(db, ["phase", "activity", "task"])
    if any(is_started(doc) for doc in docs if doc["type"] == "task"):
        raise AgentError(
            gettext("Cet agent a déjà travaillé : son rôle ne peut plus changer.")
        )
    save_documents(
        db,
        [{"_id": doc["_id"], "_rev": doc["_rev"], "_deleted": True} for doc in docs],
    )


def update_agent(agent, agent_doc, data):
    """Save the changes of the edit page. Returns the number of tasks created."""
    new_role = data["role"]
    assigned = data["administrative_levels"]
    if new_role != agent.role:
        _remove_untouched_tasks(agent)
        agent.role = new_role
        added = assigned
    else:
        before = statistics.assigned_level_ids(agent_doc)
        added = [level for level in assigned if str(level["id"]) not in before]
    # first the tasks: the app shows a locality as soon as it is in the agent document
    created = create_tasks(agent, added) if added else 0

    nsc = NoSQLClient()
    fields = {
        "name": data["name"],
        "email": data["email"],
        "phone": data["phone"],
        "sex": data["sex"],
        "role": new_role,
        "administrative_levels": assigned,
    }
    nsc.update_doc(nsc.get_db(agent.no_sql_db_name), agent_doc["_id"], fields)
    agent.fullname = full_name(data)
    agent.active = data["active"]
    if data["password"]:
        agent.password = make_password(data["password"])
    agent.simple_save()
    sync.refresh_agent(agent)
    return created
