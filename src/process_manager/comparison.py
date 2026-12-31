"""Comparison of MySQL and CouchDB. Read only: nothing is ever changed."""

from django.utils.translation import gettext

from authentication.models import Facilitator
from no_sql_client import NoSQLClient
from process_manager.models import Activity, Phase, Project, Task

COMMON_FIELDS = ("name", "description")

# type of document: model, compared fields, parents
PROCESS = {
    "project": (Project, COMMON_FIELDS, ()),
    "phase": (Phase, COMMON_FIELDS + ("order",), ("project",)),
    "activity": (
        Activity,
        COMMON_FIELDS + ("order", "total_tasks"),
        ("project", "phase"),
    ),
    "task": (
        Task,
        COMMON_FIELDS + ("order", "manager_role"),
        ("project", "phase", "activity"),
    ),
}


def compare_process():
    """The differences of the projects, phases, activities and tasks."""
    rows = NoSQLClient().get_db("process_design").all_docs(include_docs=True)["rows"]
    docs = {row["id"]: row["doc"] for row in rows}
    for doc_type, (model, fields, parents) in PROCESS.items():
        objects = list(model.objects.select_related(*parents))
        for obj in objects:
            label = f"{doc_type} {obj.pk} ({obj.name})"
            doc = docs.get(obj.couch_id)
            if doc is None:
                yield gettext("{label} : absent de CouchDB").format(label=label)
                continue
            expected = {field: getattr(obj, field) for field in fields}
            expected["sql_id"] = obj.pk
            expected.update({f"{p}_id": getattr(obj, p).couch_id for p in parents})
            for field, value in expected.items():
                if doc.get(field) != value:
                    yield (
                        gettext(
                            "{label} : {field} différent, MySQL {value!r}, CouchDB {value2!r}"
                        ).format(
                            label=label, field=field, value=value, value2=doc.get(field)
                        )
                    )
        known = {obj.couch_id for obj in objects}
        for doc_id, doc in docs.items():
            if doc.get("type") == doc_type and doc_id not in known:
                yield gettext("{doc_type} {doc_id} : absent de MySQL").format(
                    doc_type=doc_type, doc_id=doc_id
                )


def compare_facilitators():
    """The differences of the accounts and databases of the agents."""
    nsc = NoSQLClient()
    databases = set(nsc.get_dbs())
    users = {row["id"] for row in nsc.get_db("_users").all_docs()["rows"]}
    facilitators = list(Facilitator.objects.all())
    for facilitator in facilitators:
        name = facilitator.no_sql_db_name
        if name not in databases:
            yield gettext("agent {facilitator} : base {name} absente").format(
                facilitator=facilitator.username, name=name
            )
        elif not nsc.get_db(name).get_query_result({"type": "facilitator"})[:]:
            yield gettext("agent {facilitator} : fiche absente de {name}").format(
                facilitator=facilitator.username, name=name
            )
        if f"org.couchdb.user:{facilitator.no_sql_user}" not in users:
            yield gettext("agent {facilitator} : compte CouchDB absent").format(
                facilitator=facilitator.username
            )
    known = {facilitator.no_sql_db_name for facilitator in facilitators}
    for name in sorted(databases - known):
        if name.startswith("facilitator_"):
            yield gettext("base {name} : aucun agent dans MySQL").format(name=name)
