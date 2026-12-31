"""The dashboard in English: used for presentations. The data stay in French."""

import ast
import re
from gettext import GNUTranslations
from html import unescape
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.urls import reverse
from django.utils import translation

from dashboard.checks.views import LISTS
from dashboard.history.record import KIND_OF_MODEL, save
from dashboard.history.views import FIELDS
from dashboard.maintenance import runs
from dashboard.maintenance.commands import COMMANDS
from fieldwork.couchdb import AgentCopy
from fieldwork.models import AgentTask, OtherVersion
from tests.test_statistics import StatisticsTestCase

ACTIONS = ["create", "update", "delete", "move", "run"]
AJAX = {"X-Requested-With": "XMLHttpRequest"}
FRENCH = re.compile(
    r"[àâçéèêëîïôûùœÀÉÊ«»]"
    r"|\b(le|les|des|du|une|est|pour|dans|avec|sans|aucune?|tous|toutes|nom)\b",
    re.I,
)
# data, and the language offered to the user
DATA = re.compile(r"Français|French|\bM\. |Mme|\(facultatif\)")


def read_catalog(language):
    """[(msgid, translation)] of the .po file, plural forms included."""
    path = Path(settings.LOCALE_PATHS[0]) / language / "LC_MESSAGES/django.po"
    entries = []
    for block in path.read_text().split("\n\n")[1:]:
        texts = {}
        for key, value in re.findall(
            r'^(msg\S+) ((?:".*"\n?)+)', block + "\n", re.MULTILINE
        ):
            lines = value.strip().split("\n")
            texts[key] = "".join(ast.literal_eval(line) for line in lines)
        for key, text in texts.items():
            if key.startswith("msgstr"):
                plural = key == "msgstr[1]"
                entries.append((texts["msgid_plural" if plural else "msgid"], text))
    return entries


class CatalogTests(StatisticsTestCase):
    def test_complete_and_consistent(self):
        catalogs = {}
        for language in ("fr", "en"):
            catalogs[language] = read_catalog(language)
            for msgid, text in catalogs[language]:
                with self.subTest(language=language, msgid=msgid):
                    self.assertTrue(text)
                    names = r"%\(\w+\)s|\{\w*(?:!r)?\}"
                    self.assertEqual(
                        set(re.findall(names, msgid)), set(re.findall(names, text))
                    )
        ids = [{msgid for msgid, _ in entries} for entries in catalogs.values()]
        self.assertEqual(*ids)
        self.assertGreater(len(ids[0]), 400)

    def test_compiled(self):
        """The .mo files, the ones that are used, follow the .po files."""
        for language in ("fr", "en"):
            path = Path(settings.LOCALE_PATHS[0]) / language / "LC_MESSAGES/django.mo"
            with path.open("rb") as file:
                compiled = list(GNUTranslations(file)._catalog.values())
            texts = [text for _, text in read_catalog(language)]
            self.assertEqual(sorted(compiled[1:]), sorted(texts))


class EnglishPagesTests(StatisticsTestCase):
    def test_no_french_text(self):
        user = self.login(admin=True)
        run = runs.start_trial(COMMANDS["completer-taches"], user, {"agents": []})
        agent = self.fc.no_sql_db_name
        other = self.create_agent("DARI_D", "FC", "M. DARI", ["13"])
        self.add_tasks(other, "13", [1, 0], "2025-9-7 8:0:0")
        self.add_file(self.fc, "file:///photo.jpg")
        doc = self.add_file(self.fc, "file:///photo2.jpg")
        AgentCopy(self.fc).write()
        copied = AgentTask.objects.get(couch_id=doc["_id"])
        OtherVersion.objects.create(
            agent_task=copied,
            kind=OtherVersion.CONFLICT,
            couch_rev="1-z",
            content={"form_response": [{"nombre": 3}]},
            missing={"answers": ["0/nombre"], "files": {"PV": "proof_of_work/a.jpg"}},
            status=OtherVersion.TO_REVIEW,
        )
        pages = [("maintenance:start", [key], {}) for key in COMMANDS]
        pages = [p for p in pages if COMMANDS[p[1][0]].form_class] + [
            ("facilitators:list", [], {}),
            ("facilitators:facilitators_list", [], {}),
            ("facilitators:detail", [agent], {}),
            ("facilitators:task_list", [agent], {}),
            ("facilitators:create", [], {}),
            ("facilitators:update", [self.fc.pk], {}),
            ("facilitators:import", [], {}),
            ("diagnostics:diagnostics", [], {}),
            ("diagnostics:results", [], {}),
            ("diagnostics:results", [], {"commune": "11"}),
            ("zones:list", [], {}),
            ("zones:results", [], {}),
            ("zones:results", [], {"arrondissement": "12"}),
            ("zones:results", [], {"village": "14"}),
            ("checks:list", [], {}),
            *[("checks:results", [], {"list": key}) for key in LISTS],
            ("checks:versions", [copied.pk], {}),
            ("checks:versions_recent", [], {}),
            ("projects:list", [], {}),
            ("projects:create", [], {}),
            ("phases:list", [], {}),
            ("phases:phase_Detail", [self.phase.pk], {}),
            ("phases:delete", [self.phase.pk], {}),
            ("activities:list", [], {}),
            ("activities:activity_Detail", [self.activities[0].pk], {}),
            ("tasks:list", [], {}),
            ("tasks:results", [], {}),
            ("tasks:task_detail", [self.tasks[0].pk], {}),
            ("tasks:update", [self.tasks[0].pk], {}),
            ("accounts:list", [], {}),
            ("accounts:create", [], {}),
            ("maintenance:list", [], {}),
            ("history:list", [], {}),
            ("authentication:my_password", [], {}),
            ("history:results", [], {}),
            ("maintenance:run", [run.pk], {}),
        ]
        everything = [[field, "a", "b"] for field in FIELDS]
        for action, kind in zip(ACTIONS, KIND_OF_MODEL.values()):
            save(user, action, kind, 1, "X", everything)
        save(user, "run", "maintenance", run.pk, run.command, everything)
        with translation.override("en"):
            urls = [(reverse(f"dashboard:{n}", args=a), q) for n, a, q in pages]
        for url, query in urls:
            with self.subTest(url=url, query=query):
                response = self.client.get(url, query, headers=AJAX)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.get_french_texts(response.content.decode()), [])

    def test_change_of_several_accounts(self):
        self.login(admin=True)
        account = User.objects.create_user("a", "a@exemple.bj", "x")
        with translation.override("en"):
            url = reverse("dashboard:accounts:bulk")
        for action in ("staff", "admin", "none", "delete"):
            for confirmed in ({}, {"confirmed": "1"}):
                with self.subTest(action=action, confirmed=confirmed):
                    data = {"accounts": [account.pk], "action": action, **confirmed}
                    page = self.client.post(url, data, follow=True)
                    self.assertEqual(self.get_french_texts(page.content.decode()), [])

    def test_no_text_in_the_stylesheet(self):
        css = Path(finders.find("css/edcc.css")).read_text()
        self.assertEqual(re.findall(r'content: "[^"]*[a-zA-Z][^"]*"', css), [])

    @staticmethod
    def get_french_texts(html):
        html = re.sub(r"<!--.*?-->|(?s:<style.*?</style>)", "", html)
        scripts = re.findall(r"(?s)<script[^>]*>(.*?)</script>", html)
        texts = re.findall(r'"([^"\n]*)"', " ".join(scripts))
        html = re.sub(r"(?s)<script.*?</script>", "", html)
        texts += re.findall(
            r'(?:title|placeholder|aria-label|alt|data-more)="([^"]*)"', html
        )
        texts += re.sub(r"<[^>]*>", "\n", html).split("\n")
        texts = [unescape(text).strip() for text in texts]
        # keys of the types of localities, in the scripts
        return [
            text
            for text in texts
            if FRENCH.search(DATA.sub("", text)) and text != "département"
        ]
