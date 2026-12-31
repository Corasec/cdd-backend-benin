"""In-memory replacements of the external services (CouchDB and file storage)."""

import copy
import uuid
from io import BytesIO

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


class FakeDatabase(dict):
    def __init__(self):
        super().__init__()
        self.writes = []  # documents changed by update_cloudant_document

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
