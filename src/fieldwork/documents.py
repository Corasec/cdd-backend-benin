"""The tasks of an agent, read in MySQL, in the shape used by the pages."""

from urllib.parse import quote

from dashboard import statistics
from fieldwork.models import AgentFile


def get_attachment(file):
    uri = quote(file.path) if file.status == AgentFile.RECEIVED else file.path
    return {
        "name": file.name,
        "type": file.type,
        "attachment": {"uri": uri} if uri else None,
    }


def get_task_documents(agent, level_ids):
    """Without the form and the answers, see `add_answers`. The dates are the ones of
    the phone."""
    levels = statistics.get_levels()
    tasks = (
        agent.tasks.filter(removed=False, level_id__in=level_ids)
        .select_related("task__phase", "task__activity")
        .prefetch_related("files")
        .defer("answers", "choices", "task__form")
    )
    return [
        {
            "pk": task.pk,
            "name": task.task.name,
            "order": task.task.order,
            "phase_name": task.task.phase.name,
            "phase_order": task.task.phase.order,
            "activity_name": task.task.activity.name,
            "activity_order": task.task.activity.order,
            "administrative_level_id": task.level_id,
            "administrative_level_name": (
                levels[task.level_id].name if task.level_id in levels else task.level_id
            ),
            "completed": task.completed,
            "completed_date": statistics.local_date(task.completed_at),
            "attachments": [get_attachment(file) for file in task.files.all()],
        }
        for task in tasks
    ]


def add_answers(agent, documents):
    """Complete the few documents shown on a page."""
    tasks = agent.tasks.prefetch_related("version").in_bulk(
        [d["pk"] for d in documents]
    )
    for document in documents:
        task = tasks[document["pk"]]
        document["form"] = task.version.form
        document["form_response"] = task.answers
