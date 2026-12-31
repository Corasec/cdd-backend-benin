from dashboard.filters import LevelFilterForm, ProcessFilterForm


class DiagnosticsForm(ProcessFilterForm, LevelFilterForm):
    field_order = [
        "departement",
        "commune",
        "arrondissement",
        "village",
        "phase",
        "activity",
        "task",
    ]
