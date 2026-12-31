import logging
import threading
from urllib.parse import quote

from django.conf import settings

logger = logging.getLogger(__name__)

_failures = threading.local()


def _add_failure(message, *args):
    """Log the current exception and remember it for the user (see cdd.middleware)."""
    logger.exception(message, *args)
    _failures.count = getattr(_failures, "count", 0) + 1


def pop_failures():
    """Number of failed writes since the last call."""
    count = getattr(_failures, "count", 0)
    _failures.count = 0
    return count


class NoSQLClient:
    def __init__(
        self,
        username=settings.NO_SQL_USER,
        password=settings.NO_SQL_PASS,
        url=settings.NO_SQL_URL,
    ):
        self.username = username
        self.password = password
        self.url = url
        self.client = self.get_client()

    def get_client(self):
        from cloudant.client import CouchDB

        return CouchDB(
            self.username, self.password, url=self.url, connect=True, auto_renew=True
        )

    def get_dbs(self):
        return self.client.all_dbs()

    def get_db(self, db_name):
        return self.client[db_name]

    def read_all(self, db_name):
        """All the documents, with the revisions of the versions in conflict."""
        params = {"include_docs": "true", "conflicts": "true"}
        rows = self._get(db_name, "_all_docs", params)["rows"]
        return [row["doc"] for row in rows]

    def read_revision(self, db_name, doc_id, rev):
        """A version of a document, even if CouchDB does not show it."""
        return self._get(db_name, quote(doc_id, safe=""), {"rev": rev})

    def get_sequences(self, db_names):
        """{name: state} of the existing databases: it changes with every write."""
        sequences = {}
        for start in range(0, len(db_names), 100):  # limit of CouchDB
            response = self.client.r_session.post(
                f"{self.url}/_dbs_info",
                json={"keys": db_names[start : start + 100]},
            )
            response.raise_for_status()
            for database in response.json():
                if database.get("info"):
                    sequences[database["key"]] = str(database["info"]["update_seq"])
        return sequences

    def _get(self, db_name, path, params):
        # cloudant does not know these parameters
        db = self.get_db(db_name)
        response = db.r_session.get(f"{db.database_url}/{path}", params=params)
        response.raise_for_status()
        return response.json()

    def create_db(self, db_name, **kwargs):
        return self.client.create_database(db_name, **kwargs)

    def delete_db(self, db_name):
        try:
            self.client.delete_database(db_name)
        except Exception:
            _add_failure("CouchDB: database %s not deleted", db_name)

    def create_document(self, db, data, **kwargs):
        new_document = db.create_document(data, **kwargs)
        return new_document

    def update_doc(self, db, id, doc_new: dict):
        """Change some fields of a document. None means unknown: the field is kept."""
        try:
            doc = db[id]
            for k, v in doc_new.items():
                if v is not None:
                    doc[k] = v
            doc.save()
        except Exception:
            _add_failure("CouchDB: document %s not updated", id)
            return {}
        return doc

    def update_cloudant_document(self, db, doc_id, doc_new: dict):
        _p = {}
        try:
            from cloudant.document import Document

            _p = Document(db, doc_id)

            for k, v in doc_new.items():
                _p.field_set(_p, k, v)

            _p.save()
        except Exception:
            _add_failure("CouchDB: document %s not updated", doc_id)
            return {}
        return _p

    def create_user(self, username, password):
        db = self.get_db("_users")
        return db.create_document(
            {
                "_id": f"org.couchdb.user:{username}",
                "name": username,
                "type": "user",
                "roles": [],
                "password": password,
            }
        )

    def delete_document(self, db, document_id):
        try:
            db[document_id].delete()
        except KeyError:
            logger.warning("CouchDB: document %s already deleted", document_id)
        except Exception:
            _add_failure("CouchDB: document %s not deleted", document_id)

    def delete_user(self, username, no_sql_db=None):
        db = self.get_db("_users")
        self.delete_document(db, f"org.couchdb.user:{username}")
        if no_sql_db:
            self.delete_db(no_sql_db)

    def add_member_to_database(self, db, username, roles=None):
        security_doc = db.get_security_document()
        members = security_doc["members"]
        if "name" in members:
            members["name"].append(username)
        else:
            members["names"] = [username]

        if roles:
            members["roles"] = roles
        security_doc.save()
