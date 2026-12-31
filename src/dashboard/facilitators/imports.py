"""Creation of agents from an Excel file.

The file has one line by locality. It is first compared with the localities and with the
existing agents (`read_plan`, which writes nothing), then each agent is saved separately
(`save`): one refused agent never stops the others.
"""

import difflib
import re
import secrets
from collections import defaultdict

from django.core import signing
from django.utils.translation import gettext
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard import statistics
from dashboard.agents import (
    LEVEL_OF_ROLE,
    AgentError,
    create_agent,
    update_agent,
    with_parents,
)
from dashboard.history.record import agent_values, record_agent
from dashboard.models import Change
from dashboard.utils import strip_accents
from no_sql_client import NoSQLClient

SALT = "agent-import"
PREVIEW_VALIDITY = 3600  # seconds
MAX_ROWS = 5000
LEVEL_TYPES = list(ADMINISTRATIVE_LEVEL_TYPE.values)
SEXES = {
    **dict.fromkeys(["MASCULIN", "M", "M.", "H", "HOMME"], "M."),
    **dict.fromkeys(["FEMININ", "F", "MME", "FEMME"], "Mme"),
}
NEW, EXISTING, ERROR = "new", "existing", "error"


class FileError(Exception):
    """The file cannot be read at all. The message is shown to the user."""


def normalize(value):
    """To compare names whatever the accents, the case, the apostrophes and hyphens."""
    text = strip_accents(str(value or "")).upper()
    return " ".join(re.sub(r"[^A-Z0-9.]+", " ", text).split())


def phone_numbers(value):
    """The last 8 digits: the numbers got two more digits at the beginning."""
    return {
        re.sub(r"\D", "", part)[-8:]
        for part in re.split(r"[/,;]", str(value or ""))
        if len(re.sub(r"\D", "", part)) >= 8
    }


def level_columns(role):
    """["département", "commune"...], down to the level where the role works."""
    return LEVEL_TYPES[: LEVEL_TYPES.index(LEVEL_OF_ROLE[role]) + 1]


def template(role):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = role
    levels = [level.upper() for level in level_columns(role)]
    sheet.append([*levels, "NOM", "SEXE", "CONTACT", "IDENTIFIANT"])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 24
    help_sheet = workbook.create_sheet("Mode d'emploi")
    help_sheet.column_dimensions["A"].width = 110
    for line in [
        "Une ligne par localité : répéter le nom de l'agent pour chacune de ses localités.",
        "NOM : nom et prénoms. SEXE : Masculin ou Féminin.",
        "IDENTIFIANT : facultatif, à remplir pour distinguer deux agents du même nom.",
        "Un agent qui existe déjà reçoit les nouvelles localités et garde les anciennes.",
        "Rien n'est enregistré avant la confirmation sur la page suivante.",
    ]:
        help_sheet.append([line])
    return workbook


def _text(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").split())


def read_rows(file, role):
    """[{"line": 2, "NOM": ...}] from the sheet named like the role, or the first one."""
    try:
        workbook = load_workbook(file, read_only=True, data_only=True)
    except Exception as error:
        raise FileError(
            gettext("Ce fichier n'est pas un fichier Excel (.xlsx).")
        ) from error
    sheet = workbook[role] if role in workbook.sheetnames else workbook.worksheets[0]
    lines = sheet.iter_rows(values_only=True)
    header = [normalize(cell) for cell in next(lines, [])]
    needed = [normalize(level) for level in level_columns(role)] + ["NOM"]
    missing = [name for name in needed if name not in header]
    if missing:
        raise FileError(gettext("Colonnes manquantes : ") + ", ".join(missing) + ".")
    rows = []
    for number, line in enumerate(lines, start=2):
        if number > MAX_ROWS:
            raise FileError(
                gettext("Le fichier dépasse {MAX_ROWS} lignes.").format(
                    MAX_ROWS=MAX_ROWS
                )
            )
        row = {}
        for name, value in zip(header, line):
            if name:
                row.setdefault(name, _text(value))
        if any(row.get(name) for name in needed):
            rows.append({**row, "line": number})
    if not rows:
        raise FileError(gettext("Le fichier ne contient aucune ligne."))
    return rows


def find_level(levels, row, role):
    """The locality of the line, searched from the department down.

    A name alone is not enough: two communes may have a locality of the same name.
    """
    candidates = levels.of_type(LEVEL_TYPES[0])
    found = None
    for type_ in level_columns(role):
        asked = row.get(normalize(type_))
        if not asked:
            raise AgentError(
                gettext("ligne {line} : {type_} non renseigné").format(
                    line=row["line"], type_=gettext(type_)
                )
            )
        by_name = {normalize(level.name): level for level in candidates}
        previous, found = found, by_name.get(normalize(asked))
        if found is None:
            text = gettext("ligne {line} : {type_} « {asked} » introuvable").format(
                line=row["line"], type_=gettext(type_), asked=asked
            )
            if previous:
                text += gettext(" dans {previous}").format(previous=previous.name)
            close = difflib.get_close_matches(normalize(asked), by_name, 1, 0.75)
            if close:
                text += gettext(" (peut-être {name})").format(
                    name=by_name[close[0]].name
                )
            raise AgentError(text)
        candidates = levels.children(found.id)
    return found


def make_username(name, taken):
    words = name.split()
    base = "_".join(words[:2])
    username, number = base, 2
    while username_key(username) in taken:
        username, number = f"{base}_{number}", number + 1
    return username


def username_key(username):
    """MySQL ignores the case and the accents when it looks for a duplicate."""
    return strip_accents(username).lower()


class ExistingAgents:
    def __init__(self):
        self.by_username = {}
        self.by_name = defaultdict(list)
        for agent in Facilitator.objects.all():
            self.by_username[username_key(agent.username)] = agent
            name = agent.fullname or agent.get_name() or ""
            self.by_name[normalize(re.sub(r"^(M\.|Mme)\s", "", name))].append(agent)

    def find(self, name, username, phones):
        """The agent already created, or None. Raises when it is not certain."""
        if username:
            return self.by_username.get(username_key(username))
        agents = self.by_name.get(normalize(name), [])
        if not agents:
            return None
        advice = gettext("remplir la colonne IDENTIFIANT")
        if len(agents) > 1:
            raise AgentError(
                gettext("plusieurs agents existants portent ce nom : {advice}").format(
                    advice=advice
                )
            )
        known = phone_numbers(get_document(agents[0]).get("phone"))
        if phones and known and not phones & known:
            raise AgentError(
                gettext(
                    "{username} porte le même nom avec un autre téléphone : {advice} (« {username} » si c'est la même personne)"
                ).format(username=agents[0].username, advice=advice)
            )
        return agents[0]


def get_document(agent):
    db = NoSQLClient().get_db(agent.no_sql_db_name)
    return next(iter(db.get_query_result({"type": "facilitator"})[:]), {})


def read_plan(rows, role):
    """What would be done for each agent of the file. Writes nothing."""
    levels = statistics.get_levels()
    existing = ExistingAgents()
    taken = set(existing.by_username)

    owners = defaultdict(set)
    agents = [a for a in statistics.real_agents() if a.role == role]
    for db_name, data in statistics.get_agents_data(agents).items():
        for id in data.level_ids:
            owners[id].add(db_name)
    usernames = {agent.no_sql_db_name: agent.username for agent in agents}

    groups = defaultdict(list)
    for row in rows:
        key = (username_key(row.get("IDENTIFIANT", "")), normalize(row["NOM"]))
        groups[key].append(row)

    plan = []
    in_file = defaultdict(set)
    for (username, _), lines in groups.items():
        name = lines[0]["NOM"]
        entry = {
            "name": name,
            "lines": [line["line"] for line in lines],
            "username": lines[0].get("IDENTIFIANT", ""),
            "levels": [],
            "errors": [],
            "warnings": [],
        }
        plan.append(entry)
        errors, warnings = entry["errors"], entry["warnings"]
        if not normalize(name):
            errors.append(gettext("nom non renseigné"))
            continue

        found = {}
        for line in lines:
            try:
                level = find_level(levels, line, role)
                found[level.id] = level
            except AgentError as error:
                errors.append(str(error))
        entry["levels"] = [level.name for level in found.values()]

        contacts = [line.get("CONTACT", "") for line in lines if line.get("CONTACT")]
        numbers = [phone_numbers(contact) for contact in contacts]
        if numbers and not set.intersection(*numbers) and len(set(contacts)) > 1:
            errors.append(
                gettext(
                    "plusieurs téléphones pour ce nom : s'il s'agit de deux personnes, "
                    "remplir la colonne IDENTIFIANT"
                )
            )
        phones = set().union(*numbers)
        try:
            agent = existing.find(name, username, phones)
        except AgentError as error:
            errors.append(str(error))
            continue

        for id, level in found.items():
            others = {
                usernames[db_name]
                for db_name in owners[id]
                if not agent or db_name != agent.no_sql_db_name
            } | (in_file[id] - {name})
            in_file[id].add(name)
            if others:
                warnings.append(
                    gettext("{level} : déjà confié à {names}").format(
                        level=level.name, names=", ".join(sorted(others))
                    )
                )

        payload = {"role": role, "level_ids": list(found)}
        if agent:
            entry["status"] = EXISTING
            entry["username"] = agent.username
            if agent.role != role:
                errors.append(
                    gettext("cet agent existe avec le rôle {role}").format(
                        role=agent.role
                    )
                )
            payload["agent"] = agent.pk
            assigned = statistics.assigned_level_ids(get_document(agent))
            entry["levels"] = [
                lv.name for id, lv in found.items() if id not in assigned
            ]
            if not entry["levels"] and not errors:
                entry["nothing"] = True
        else:
            entry["status"] = NEW
            sexes = {line["SEXE"] for line in lines if line.get("SEXE")}
            sex = {SEXES.get(normalize(value)) for value in sexes}
            if len(sex) != 1 or None in sex:
                errors.append(gettext("SEXE : indiquer Masculin ou Féminin"))
            wanted = make_username(name, set())
            entry["username"] = entry["username"] or make_username(name, taken)
            if not username and entry["username"] != wanted:
                warnings.append(
                    gettext("identifiant {wanted} déjà pris par un autre agent").format(
                        wanted=wanted
                    )
                )
            taken.add(username_key(entry["username"]))
            payload.update(
                name=name,
                username=entry["username"],
                sex=next(iter(sex), None),
                phone=contacts[0] if contacts else "",
            )
        if not errors and not entry.get("nothing"):
            # the browser sends it back, agent by agent: it cannot be changed
            entry["token"] = signing.dumps(payload, salt=SALT)
    for entry in plan:
        if entry["errors"]:
            entry["status"] = ERROR
    order = [ERROR, NEW, EXISTING]
    return sorted(plan, key=lambda e: (order.index(e["status"]), e["lines"][0]))


def make_password():
    """Easy to type on a phone: no capital letter nor character which looks like another."""
    letters, digits = "abcdefghjkmnpqrstuvwxyz", "23456789"
    word = "".join(secrets.choice(letters) for _ in range(6))
    return word + "".join(secrets.choice(digits) for _ in range(4))


def save(token, user, password=""):
    """Save one agent of the preview. Returns what the page shows.

    `password`: the one chosen for every new account, or a different one for each
    account when it is empty. It is never saved in clear.
    """
    try:
        data = signing.loads(token, salt=SALT, max_age=PREVIEW_VALIDITY)
    except signing.BadSignature as error:
        raise AgentError(
            gettext("L'aperçu a expiré : envoyer le fichier de nouveau.")
        ) from error
    if "agent" in data:
        agent = Facilitator.objects.filter(pk=data["agent"], role=data["role"]).first()
        doc = get_document(agent) if agent else {}
        if not doc:
            raise AgentError(gettext("Cet agent n'existe plus."))
        assigned = doc.get("administrative_levels") or []
        before = {str(level["id"]) for level in assigned}
        added = [lv for lv in with_parents(data["level_ids"]) if lv["id"] not in before]
        before = agent_values(agent, doc)
        created = update_agent(
            agent,
            doc,
            {
                **{key: doc.get(key) for key in ("name", "email", "phone", "sex")},
                "role": agent.role,
                "active": agent.active,
                "password": "",
                "administrative_levels": assigned + added,
            },
        )
        record_agent(user, Change.UPDATE, agent, before)
        return {"username": agent.username, "tasks": created}

    if Facilitator.objects.filter(username=data["username"]).exists():
        raise AgentError(
            gettext("L'identifiant {username} est déjà utilisé.").format(
                username=data["username"]
            )
        )
    password = password or make_password()
    agent = create_agent(
        {
            **{key: data[key] for key in ("name", "username", "sex", "phone", "role")},
            "email": "",
            "password": password,
            "administrative_levels": with_parents(data["level_ids"]),
        }
    )
    record_agent(user, Change.CREATE, agent)
    return {"username": data["username"], "password": password}
