import re
from io import BytesIO
from unittest import mock

from django.contrib.auth.hashers import check_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from authentication.models import Facilitator
from dashboard.facilitators import imports
from tests.test_agent_pages import AgentPagesTestCase

HEADER = [
    "DÉPARTEMENT",
    "COMMUNE",
    "ARRONDISSEMENT",
    "VILLAGE",
    "NOM",
    "SEXE",
    "CONTACT",
]
GAH = ["Borgou", "Nikki", "Ouénou", "Gah"]
TASSO = ["BORGOU", "NIKKI", "OUENOU", "TASSO"]
PARTAGO = ["DONGA", "BASSILA", "ALEDJO", "PARTAGO"]


class ImportTests(AgentPagesTestCase):
    def file(self, rows, header=HEADER, sheet="FC"):
        workbook = Workbook()
        workbook.active.title = "Autre"
        page = workbook.create_sheet(sheet)
        for row in [header, *rows]:
            page.append(row)
        content = BytesIO()
        workbook.save(content)
        return SimpleUploadedFile("agents.xlsx", content.getvalue())

    def preview(self, rows, role="FC", **kwargs):
        url = reverse("dashboard:facilitators:import")
        return self.client.post(url, {"role": role, "file": self.file(rows, **kwargs)})

    def plan(self, rows, **kwargs):
        return {e["name"]: e for e in self.preview(rows, **kwargs).context["plan"]}

    def save(self, entry, **data):
        url = reverse("dashboard:facilitators:import_agent")
        return self.client.post(url, {"token": entry["token"], **data})

    def test_preview_writes_nothing(self):
        before = {name: len(db) for name, db in self.couch.items()}
        response = self.preview([[*GAH, "SABI Orou", "Masculin", 97000000]])
        self.assertContains(response, "Enregistrer 1 agent(s) FC")
        self.assertEqual(Facilitator.objects.count(), 4)
        self.assertEqual({name: len(db) for name, db in self.couch.items()}, before)

    def test_agent_with_two_localities(self):
        plan = self.plan(
            [
                [*GAH, "SABI Orou", "Masculin", 97000000],
                [*TASSO, "Sabi  OROU", "Masculin", "97 00 00 00"],
                [None] * 7,
            ]
        )
        entry = plan["SABI Orou"]
        self.assertEqual((entry["status"], entry["lines"]), ("new", [2, 3]))
        self.assertIn("déjà confié à ALI_A", entry["warnings"][0])
        result = self.save(entry).json()
        agent = Facilitator.objects.get(username=result["username"])
        self.assertEqual((agent.username, agent.role), ("SABI_Orou", "FC"))
        self.assertEqual(agent.fullname, "M. SABI Orou")
        self.assertTrue(check_password(result["password"], agent.password))
        self.assertEqual(self.doc(agent)["phone"], "97000000")
        self.assertEqual(
            {name[0] for name in self.task_names(agent)},
            {"13", "14"},
        )
        # the same preview sent twice does not create a second account
        self.assertEqual(self.save(entry).status_code, 400)
        self.assertEqual(Facilitator.objects.count(), 5)

    def test_same_password_for_every_account(self):
        plan = self.plan([[*GAH, "SABI Orou", "M", ""], [*TASSO, "DOSSA Eve", "F", ""]])
        response = self.save(plan["SABI Orou"], password="123")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["stop"])
        self.assertEqual(Facilitator.objects.count(), 4)
        for entry in plan.values():
            result = self.save(entry, password="Zk4-tulipe").json()
            agent = Facilitator.objects.get(username=result["username"])
            self.assertTrue(check_password("Zk4-tulipe", agent.password))
            # the whole password: its first letters can be in the random salt
            self.assertNotIn("Zk4-tulipe", agent.password)
        # an existing agent keeps its own password
        before = Facilitator.objects.get(username="SABI_Orou").password
        entry = self.plan([[*PARTAGO, "SABI Orou", "M", ""]])["SABI Orou"]
        self.save(entry, password="Autre-9-mot")
        self.assertEqual(Facilitator.objects.get(username="SABI_Orou").password, before)

    def test_same_name_in_another_commune_is_not_taken(self):
        for id, name, type_, parent in [
            ("31", "BANIKOARA", "commune", "10"),
            ("32", "OUENOU", "arrondissement", "31"),
        ]:
            self.couch["administrative_levels"].create_document(
                {
                    "type": "administrative_level",
                    "administrative_id": id,
                    "name": name,
                    "administrative_level": type_,
                    "parent_id": parent,
                }
            )
        header = [*HEADER[:3], *HEADER[4:]]
        for commune, id in [("BANIKOARA", "32"), ("NIKKI", "12")]:
            rows = [["BORGOU", commune, "OUENOU", f"X {commune}", "F", ""]]
            entry = self.plan(rows, role="SC", header=header, sheet="SC")[
                f"X {commune}"
            ]
            self.save(entry)
            agent = Facilitator.objects.get(username=f"X_{commune}")
            self.assertEqual(
                self.doc(agent)["administrative_levels"][-1]["id"], id, commune
            )

    def test_wrong_locality_does_not_stop_the_others(self):
        plan = self.plan(
            [
                [*GAH[:3], "Gahh", "SABI Orou", "M", ""],
                [*PARTAGO[:3], "TASSO", "GADO Paul", "M", ""],
                [*GAH, "DOSSA Eve", "Féminin", ""],
            ]
        )
        self.assertIn("peut-être GAH", plan["SABI Orou"]["errors"][0])
        self.assertIn("introuvable dans ALEDJO", plan["GADO Paul"]["errors"][0])
        self.assertNotIn("token", plan["SABI Orou"])
        self.assertEqual(self.save(plan["DOSSA Eve"]).status_code, 200)

    def test_two_agents_never_share_an_account(self):
        plan = self.plan(
            [
                [*GAH, "ALI A Zime", "M", ""],
                [*TASSO, "ALI A Yarou", "M", ""],
                [*PARTAGO, "GADO Paul", "M", "97000001"],
                [*TASSO, "GADO Paul", "M", "97000002"],
            ]
        )
        # ALI_A is already the account of somebody else
        self.assertEqual(plan["ALI A Zime"]["username"], "ALI_A_2")
        self.assertEqual(plan["ALI A Yarou"]["username"], "ALI_A_3")
        self.assertIn("déjà pris", plan["ALI A Zime"]["warnings"][-1])
        self.assertIn("plusieurs téléphones", plan["GADO Paul"]["errors"][0])

    def test_username_column_separates_two_agents(self):
        response = self.preview(
            [
                [*PARTAGO, "GADO Paul", "M", "97000001", "GADO_P1"],
                [*TASSO, "GADO Paul", "M", "97000002", "GADO_P2"],
            ],
            header=[*HEADER, "IDENTIFIANT"],
        )
        names = [entry["username"] for entry in response.context["plan"]]
        self.assertEqual(names, ["GADO_P1", "GADO_P2"])
        self.assertEqual(response.context["to_save"], 2)

    def test_existing_agent_gets_only_the_new_locality(self):
        self.doc(self.fc).update(name="ALI", sex="M.", phone="0197000000 / 95 11 22 33")
        work = {k: dict(v) for k, v in self.db(self.fc).items() if v["type"] == "task"}
        plan = self.plan(
            [[*GAH, "ALI", "", "97000000"], [*PARTAGO, "ALI", "", "97000000"]]
        )
        entry = plan["ALI"]
        self.assertEqual((entry["status"], entry["username"]), ("existing", "ALI_A"))
        self.assertEqual(entry["levels"], ["PARTAGO"])
        self.assertEqual(self.save(entry).json(), {"username": "ALI_A", "tasks": 2})
        ids = [lv["id"] for lv in self.doc(self.fc)["administrative_levels"]]
        self.assertEqual(ids[:5], ["13", "14", "10", "11", "12"])
        self.assertEqual(ids[5:], ["20", "21", "22", "23"])
        for id, doc in work.items():
            self.assertEqual(dict(self.db(self.fc)[id]), doc)
        # nothing left to do
        again = self.plan([[*GAH, "ALI", "", "97000000"]])["ALI"]
        self.assertTrue(again["nothing"])

    def test_same_name_with_another_phone_is_not_merged(self):
        self.doc(self.fc)["phone"] = "97000000"
        entry = self.plan([[*PARTAGO, "ALI", "M", "95000000"]])["ALI"]
        self.assertIn("autre téléphone", entry["errors"][0])

    def test_unreadable_files(self):
        url = reverse("dashboard:facilitators:import")
        file = SimpleUploadedFile("agents.xlsx", b"texte")
        response = self.client.post(url, {"role": "FC", "file": file})
        self.assertContains(response, "pas un fichier Excel")
        response = self.preview([["x"]], header=["NOM"])
        self.assertContains(response, "Colonnes manquantes")
        self.assertContains(self.preview([]), "aucune ligne")
        entry = self.plan([[*GAH, "SABI Orou", "?", ""]])["SABI Orou"]
        self.assertIn("SEXE", entry["errors"][0])

    def test_changed_or_old_preview_is_refused(self):
        entry = self.plan([[*GAH, "SABI Orou", "M", ""]])["SABI Orou"]
        self.assertEqual(self.save({"token": entry["token"] + "x"}).status_code, 400)
        with mock.patch.object(imports, "PREVIEW_VALIDITY", -1):
            self.assertEqual(self.save(entry).status_code, 400)
        self.assertEqual(Facilitator.objects.count(), 4)

    def test_template_can_be_read_back(self):
        url = reverse("dashboard:facilitators:import_template")
        content = self.client.get(url, {"role": "SC"}).content
        header = [cell.value for cell in load_workbook(BytesIO(content))["SC"][1]]
        self.assertNotIn("VILLAGE", header)
        self.assertEqual(header[:3], HEADER[:3])
        self.assertEqual(self.client.get(url, {"role": "x"}).status_code, 404)

    def test_only_administrators(self):
        self.client.logout()
        self.login()
        for name in ("import", "import_template", "import_agent"):
            url = reverse(f"dashboard:facilitators:{name}")
            for method in (self.client.get, self.client.post):
                self.assertNotEqual(method(url, {"role": "FC"}).status_code, 200, name)

    def test_password(self):
        passwords = {imports.make_password() for _ in range(50)}
        self.assertEqual(len(passwords), 50)
        for password in passwords:
            self.assertTrue(re.fullmatch(r"[a-z]{6}[2-9]{4}", password))
