from django.contrib.auth.mixins import LoginRequiredMixin
from django.views import generic

from dashboard.mixins import AJAXRequestMixin, JSONResponseMixin
from dashboard.statistics import get_levels


class GetChoicesForNextAdministrativeLevelView(
    AJAXRequestMixin, LoginRequiredMixin, JSONResponseMixin, generic.View
):
    def get(self, request, *args, **kwargs):
        levels = get_levels()
        children = levels.children(request.GET.get("parent_id", ""))
        if (
            children
            and request.GET.get("exclude_lower_level")
            and not levels.children(children[0].id)
        ):
            children = []
        data = [
            {
                "administrative_id": level.id,
                "name": level.name,
                "administrative_level": level.type,
                "parent_id": level.parent_id,
            }
            for level in children
        ]
        return self.render_to_json_response(data, safe=False)


class GetAncestorAdministrativeLevelsView(
    AJAXRequestMixin, LoginRequiredMixin, JSONResponseMixin, generic.View
):
    def get(self, request, *args, **kwargs):
        path = get_levels().path(request.GET.get("administrative_id"))
        return self.render_to_json_response([lv.id for lv in path[:-1]], safe=False)
