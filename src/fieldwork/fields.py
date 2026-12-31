import json

from django.db import models


class OrderedJSONField(models.TextField):
    """JSON saved as a text: the JSON columns of MySQL lose the order of the keys,
    which is the order of the questions on the pages."""

    def from_db_value(self, value, expression, connection):
        return None if value is None else json.loads(value)

    def to_python(self, value):
        return json.loads(value) if isinstance(value, str) else value

    def get_prep_value(self, value):
        return None if value is None else json.dumps(value, ensure_ascii=False)

    def value_to_string(self, obj):
        return self.get_prep_value(self.value_from_object(obj))
