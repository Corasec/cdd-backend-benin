from django.core.management.base import BaseCommand

from authentication.models import Facilitator
from no_sql_client import NoSQLClient
from process_manager.models import Activity, Phase, Project, Task

COMMON_FIELDS = ("name", "description")


def parent_id(obj, name):
    return getattr(obj, name).couch_id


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


class Command(BaseCommand):
    help = "Compare MySQL and CouchDB. Read only: nothing is ever changed."

    def handle(self, *args, **options):
        self.differences = 0
        nsc = NoSQLClient()
        self.compare_process(nsc)
        self.compare_facilitators(nsc)
        self.stdout.write(f"Différences : {self.differences}")

    def report(self, message):
        self.differences += 1
        self.stdout.write(f"- {message}")

    def compare_process(self, nsc):
        rows = nsc.get_db("process_design").all_docs(include_docs=True)["rows"]
        docs = {row["id"]: row["doc"] for row in rows}
        for doc_type, (model, fields, parents) in PROCESS.items():
            objects = list(model.objects.select_related(*parents))
            self.stdout.write(f"{doc_type} : {len(objects)} dans MySQL")
            for obj in objects:
                label = f"{doc_type} {obj.pk} ({obj.name})"
                doc = docs.get(obj.couch_id)
                if doc is None:
                    self.report(f"{label} : absent de CouchDB")
                    continue
                expected = {field: getattr(obj, field) for field in fields}
                expected["sql_id"] = obj.pk
                expected.update({f"{p}_id": parent_id(obj, p) for p in parents})
                for field, value in expected.items():
                    if doc.get(field) != value:
                        self.report(
                            f"{label} : {field} différent, "
                            f"MySQL {value!r}, CouchDB {doc.get(field)!r}"
                        )
            known = {obj.couch_id for obj in objects}
            for doc_id, doc in docs.items():
                if doc.get("type") == doc_type and doc_id not in known:
                    self.report(f"{doc_type} {doc_id} : absent de MySQL")

    def compare_facilitators(self, nsc):
        databases = set(nsc.get_dbs())
        users = {row["id"] for row in nsc.get_db("_users").all_docs()["rows"]}
        facilitators = list(Facilitator.objects.all())
        self.stdout.write(f"agents : {len(facilitators)} dans MySQL")
        for facilitator in facilitators:
            name = facilitator.no_sql_db_name
            if name not in databases:
                self.report(f"agent {facilitator.username} : base {name} absente")
            elif not nsc.get_db(name).get_query_result({"type": "facilitator"})[:]:
                self.report(f"agent {facilitator.username} : fiche absente de {name}")
            if f"org.couchdb.user:{facilitator.no_sql_user}" not in users:
                self.report(f"agent {facilitator.username} : compte CouchDB absent")
        known = {facilitator.no_sql_db_name for facilitator in facilitators}
        for name in sorted(databases - known):
            if name.startswith("facilitator_"):
                self.report(f"base {name} : aucun agent dans MySQL")
