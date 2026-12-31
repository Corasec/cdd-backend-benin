"""In-memory replacements of the external services (CouchDB and file storage)."""

import copy
import uuid
from io import BytesIO
from unittest import mock

from django.core.files.base import File
from django.core.files.storage import Storage


class MemoryStorage(Storage):
    files = {}

    def _open(self, name, mode="rb"):
        if name not in self.files:
            raise FileNotFoundError(name)
        return File(BytesIO(self.files[name]), name=name)

    def _save(self, name, content):
        self.files[name] = content.read()
        return name

    def get_available_name(self, name, max_length=None):
        # like S3Boto3Storage: an existing key is overwritten
        return name

    def exists(self, name):
        return name in self.files

    def url(self, name):
        return f"https://storage.example/bucket/{name}?X-Amz-Signature=abc"


class FakeDocument(dict):
    def __init__(self, database, data):
        super().__init__(data)
        self.database = database

    def save(self):
        dict.__setitem__(self.database, self["_id"], self)

    def delete(self):
        del self.database[self["_id"]]


class FakeQueryResult:
    """The part of cloudant's QueryResult used by the project."""

    def __init__(self, docs):
        self.docs = docs

    def __getitem__(self, key):
        # result[0] is a list holding the first document, result[:] every document
        return self.docs[key] if isinstance(key, slice) else self.docs[key : key + 1]

    def __iter__(self):
        return iter(self.docs)


class FakeSession:
    """The reads of NoSQLClient that cloudant does not offer."""

    def __init__(self, database):
        self.database = database

    def get(self, url, params):
        name = url.rsplit("/", 1)[1]
        if name != "_all_docs":
            data = self.database.conflicts[name][params["rev"]]
        else:
            docs = copy.deepcopy([dict(doc) for doc in self.database.values()])
            for doc in docs:
                if self.database.conflicts.get(doc["_id"]):
                    doc["_conflicts"] = list(self.database.conflicts[doc["_id"]])
            data = {"rows": [{"doc": doc} for doc in docs]}
        return mock.Mock(json=lambda: copy.deepcopy(data))


class FakeDatabase(dict):
    def __init__(self):
        super().__init__()
        self.writes = []  # documents changed by update_cloudant_document
        self.conflicts = {}  # {id: {revision: document}}
        self.r_session = FakeSession(self)
        self.database_url = "http://couchdb.example/db"

    def create_document(self, data, **kwargs):
        doc = FakeDocument(
            self, {"_id": uuid.uuid4().hex, "_rev": "1-a", **copy.deepcopy(data)}
        )
        doc.save()
        return doc

    def get_query_result(self, selector, fields=None, raw_result=False, limit=25):
        def matches(doc):
            return all(
                (
                    doc.get(key) in value["$in"]
                    if isinstance(value, dict)
                    else doc.get(key) == value
                )
                for key, value in selector.items()
            )

        docs = [doc for doc in self.values() if matches(doc)]
        if not raw_result:
            return FakeQueryResult(docs)
        # like CouchDB: 25 documents by default, with the asked fields only
        return {
            "docs": [
                {k: v for k, v in doc.items() if not fields or k in fields}
                for doc in docs[:limit]
            ]
        }

    def bulk_docs(self, docs):
        rows = []
        for doc in docs:
            current = self.get(doc["_id"])
            if (current or {}).get("_rev") != doc.get("_rev"):
                rows.append({"id": doc["_id"], "error": "conflict"})
                continue
            if doc.get("_deleted"):
                del self[doc["_id"]]
            else:
                self.create_document(doc)
            rows.append({"id": doc["_id"], "rev": "1-a"})
        return rows

    def get_security_document(self):
        return FakeDocument({}, {"_id": "_security", "members": {}})

    def all_docs(self, include_docs=False):
        return {"rows": [{"id": key, "doc": doc} for key, doc in self.items()]}


class FakeCouchDB(dict):
    def __init__(self):
        super().__init__()
        self.r_session = mock.Mock(post=self.dbs_info)

    def dbs_info(self, url, json):
        """The state of the databases, different after any change of their contents."""
        assert url.endswith("/_dbs_info"), url
        rows = [
            (
                {"key": name, "info": {"update_seq": repr(self[name])}}
                if name in self
                else {"key": name, "error": "not_found"}
            )
            for name in json["keys"]
        ]
        return mock.Mock(json=lambda: rows)

    def __missing__(self, name):
        self[name] = FakeDatabase()
        return self[name]

    def all_dbs(self):
        return list(self)

    def delete_database(self, name):
        del self[name]

    def create_database(self, name, **kwargs):
        return self[name]


class FakeCloudantDocument(dict):
    """The part of cloudant.document.Document used by NoSQLClient."""

    def __init__(self, database, doc_id):
        super().__init__(_id=doc_id)
        self.database = database

    @staticmethod
    def field_set(doc, key, value):
        doc[key] = value

    def save(self):
        self.database.writes.append(self["_id"])
        self.database[self["_id"]].update(copy.deepcopy(dict(self)))
