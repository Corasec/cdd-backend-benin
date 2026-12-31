"""The work of the agents, read by the other sites of the project (LDP).

Read only. The caller sends `Authorization: Bearer <EXPORT_API_KEY>`; without this
setting the addresses do not exist.

The process, its forms and the localities are read in one time. The tasks are read by
pages: `next` gives the page to ask, and `total` tells whether everything was received.
"""

import re

from django.conf import settings
from django.db.models import Exists, OuterRef, Prefetch
from django.http import Http404, JsonResponse
from django.utils.crypto import constant_time_compare
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.gzip import gzip_page

from dashboard.statistics import real_agents
from fieldwork.models import (
    AgentFile,
    AgentLevel,
    AgentTask,
    CopyState,
    FormVersion,
    Level,
)
from process_manager.models import Activity, Phase, Task

PAGE_SIZE = 500


def get_task_key(task):
    """What names a task for ever in the other sites.

    The LDP already knows the tasks by their id in CouchDB. A task created since the end
    of CouchDB has none: an agent has a task once by locality.
    """
    return task.couch_id or f"{task.agent_id}-{task.level_id}-{task.task_id}"


@method_decorator(gzip_page, name="dispatch")
class ExportView(View):
    http_method_names = ["get"]

    def dispatch(self, request, *args, **kwargs):
        key = settings.EXPORT_API_KEY
        if not key:
            raise Http404
        sent = re.fullmatch(r"Bearer (.+)", request.headers.get("Authorization", ""))
        if not sent or not constant_time_compare(sent[1], key):
            return JsonResponse({"error": "wrong key"}, status=401)
        state = CopyState.objects.first()
        if not state or not state.copied_at:
            # nothing yet: an empty answer would look like a site without any work
            return JsonResponse({"error": "no data yet"}, status=503)
        self.state = state
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return JsonResponse(
            {
                "copied_at": self.state.copied_at,
                "copy_is_late": self.state.is_late,
                **self.get_data(),
            },
            json_dumps_params={"ensure_ascii": False},
        )


class LocalitiesView(ExportView):
    def get_data(self):
        fields = ("id", "name", "type", "parent_id")
        return {"localities": list(Level.objects.order_by("pk").values(*fields))}


class ProcessView(ExportView):
    def get_data(self):
        fields = ("id", "name", "description", "order")
        return {
            "phases": list(Phase.objects.order_by("pk").values(*fields)),
            "activities": list(
                Activity.objects.order_by("pk").values(*fields, "phase_id")
            ),
            "tasks": list(Task.objects.order_by("pk").values(*fields, "activity_id")),
            "forms": [
                {"id": version.pk, "task_id": version.task_id, "form": version.form}
                for version in FormVersion.objects.order_by("pk")
            ],
        }


class WorkView(ExportView):
    """The tasks of the real agents, in the localities that they are in charge of."""

    def get_data(self):
        after = self.request.GET.get("after", "0")
        if not re.fullmatch(r"[0-9]{1,18}", after):
            raise Http404
        in_charge = AgentLevel.objects.filter(
            agent=OuterRef("agent"), level_id=OuterRef("level_id")
        )
        tasks = AgentTask.objects.filter(
            Exists(in_charge), agent__in=real_agents(), removed=False
        )
        page = list(
            tasks.filter(pk__gt=after)
            .order_by("pk")
            .select_related("agent")
            .prefetch_related(
                Prefetch("files", AgentFile.objects.order_by("position"))
            )[: PAGE_SIZE + 1]
        )
        has_more = len(page) > PAGE_SIZE
        page = page[:PAGE_SIZE]
        return {
            "total": tasks.count(),
            "next": page[-1].pk if has_more else None,
            "work": [self.as_dict(task) for task in page],
        }

    @staticmethod
    def as_dict(task):
        return {
            "key": get_task_key(task),
            "agent": task.agent.no_sql_db_name,
            "locality_id": task.level_id,
            "task_id": task.task_id,
            "form_id": task.version_id,
            "completed": task.completed,
            "completed_at": task.completed_at,
            "changed_at": task.changed_at,
            "answers": task.answers,
            "files": [
                {
                    "name": file.name,
                    "status": file.status,
                    # a place on a phone says nothing to another site
                    "path": file.path if file.status == file.RECEIVED else None,
                }
                for file in task.files.all()
            ],
        }
