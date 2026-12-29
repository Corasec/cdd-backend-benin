import tempfile

import pandas as pd
from django.contrib.auth.hashers import check_password

from authentication.functions import save_agents_fc_csv_datas_to_db
from authentication.models import Facilitator
from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard.utils import create_training_facilitators
from tests.base import ProjectTestCase


class AgentPasswordTests(ProjectTestCase):
    """Passwords are chosen by the caller and never stored in clear."""

    def test_training_accounts(self):
        create_training_facilitators(password="choisi")
        facilitator = Facilitator.objects.get(username="training1")
        self.assertTrue(check_password("choisi", facilitator.password))
        with self.assertRaises(TypeError):
            create_training_facilitators()

    def test_import(self):
        levels = self.couch["administrative_levels"]
        row = {"NOM": "DUPONT Awa", "SEXE": "Féminin", "CONTACT": "1"}
        for number, level in enumerate(
            [
                ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT,
                ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
                ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
                ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
            ]
        ):
            levels.create_document(
                {
                    "type": "administrative_level",
                    "administrative_level": level,
                    "name": level.upper(),
                    "administrative_id": str(number),
                }
            )
            row[level.upper()] = level
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as file:
            pd.DataFrame([row]).to_excel(file.name, sheet_name="FC", index=False)
            message = save_agents_fc_csv_datas_to_db(
                file.name, password="choisi", usernames={"DUPONT Awa": "DUPONT_A"}
            )
        self.assertEqual(message, "Success!")
        facilitator = Facilitator.objects.get(username="DUPONT_A")
        self.assertTrue(check_password("choisi", facilitator.password))
