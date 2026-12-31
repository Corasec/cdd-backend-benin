"""The communes drawn as an SVG map: no external service."""

import math
from collections import defaultdict

from django.utils.translation import gettext_lazy

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard import statistics
from dashboard.geo.places import get_commune
from dashboard.models import LevelPosition

SCALE = 200  # units of the drawing for one degree of latitude
FLATTENING = math.cos(math.radians(10.5))  # a degree of longitude is shorter
MARGIN = 6


class Measure:
    """`limits`: the largest value of each colour but the last one."""

    def __init__(self, label, hue, limits, legends, unit=""):
        self.label, self.hue = label, hue
        self.limits, self.legends, self.unit = limits, legends, unit

    def get_class(self, value):
        if value is None:
            return "none"
        step = sum(1 for limit in self.limits if value > limit)
        return f"{self.hue}{step}"

    @property
    def keys(self):
        return [(f"{self.hue}{i}", text) for i, text in enumerate(self.legends)]


MEASURES = {
    "progress": Measure(
        gettext_lazy("Progression"),
        "green",
        [50, 80, 90, 99.99],
        [
            gettext_lazy("50 % ou moins"),
            gettext_lazy("50 à 80 %"),
            gettext_lazy("80 à 90 %"),
            gettext_lazy("Plus de 90 %"),
            "100 %",
        ],
        " %",
    ),
    "inactive": Measure(
        gettext_lazy("Agents inactifs depuis 3 mois"),
        "red",
        [0, 1, 2, 4],
        [
            gettext_lazy("Aucun"),
            "1",
            "2",
            gettext_lazy("3 ou 4"),
            gettext_lazy("5 et plus"),
        ],
    ),
    "not_sent": Measure(
        gettext_lazy("Pièces non envoyées"),
        "red",
        [0, 50, 100, 200],
        [
            gettext_lazy("Aucune"),
            gettext_lazy("1 à 50"),
            gettext_lazy("51 à 100"),
            gettext_lazy("101 à 200"),
            gettext_lazy("Plus de 200"),
        ],
    ),
}


def project(longitude, latitude):
    return round(longitude * FLATTENING * SCALE, 1), round(-latitude * SCALE, 1)


def get_path(rings):
    parts = []
    for ring in rings:
        points = (f"{x},{y}" for x, y in (project(*point) for point in ring))
        parts.append("M" + "L".join(points) + "Z")
    return "".join(parts)


def get_center(ring):
    """Centre of gravity of an outline."""
    area = x = y = 0
    points = [project(*point) for point in ring]
    for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
        cross = x1 * y2 - x2 * y1
        area, x, y = area + cross, x + (x1 + x2) * cross, y + (y1 + y2) * cross
    if not area:
        return points[0]
    return round(x / (3 * area), 1), round(y / (3 * area), 1)


def get_view_box(communes):
    points = [project(*p) for c in communes for ring in c["rings"] for p in ring]
    left, right = min(p[0] for p in points), max(p[0] for p in points)
    top, bottom = min(p[1] for p in points), max(p[1] for p in points)
    size = max(right - left, bottom - top)
    box = [left - MARGIN, top - MARGIN, right - left + 2 * MARGIN]
    return {
        "box": " ".join(f"{n:.1f}" for n in [*box, bottom - top + 2 * MARGIN]),
        # same size on the screen whatever the zoom
        "font": f"{size / 56:.1f}",
        "point": f"{size / 90:.1f}",
    }


def get_map(levels, zone, pairs, inactive_agents, measure):
    """What the template draws; None if no commune of the zone has an outline.

    `pairs`: the (agent, task) shown on the page. `inactive_agents`: their ids.
    """
    measure_key = measure if measure in MEASURES else "progress"
    measure = MEASURES[measure_key]
    commune_type = ADMINISTRATIVE_LEVEL_TYPE.COMMUNE
    if zone is None or zone.type == ADMINISTRATIVE_LEVEL_TYPE.DÉPARTEMENT:
        ids = None if zone is None else levels.zone(zone.id)
        shown = [c for c in levels.of_type(commune_type) if ids is None or c.id in ids]
    else:
        shown = [levels.ancestor(zone.id, commune_type)]
    drawn = [(c, get_commune(c.name)) for c in shown if c and get_commune(c.name)]
    if not drawn:
        return None

    commune_of = {id: c.id for c in shown if c for id in levels.zone(c.id)}
    by_commune, by_level = defaultdict(list), defaultdict(list)
    for agent, task in pairs:
        by_commune[commune_of.get(task.level_id)].append((agent, task))
        by_level[task.level_id].append((agent, task))

    def describe(agent_tasks):
        tasks = [task for _, task in agent_tasks]
        progress = statistics.Progress.of(tasks)
        agents = {agent.pk for agent, _ in agent_tasks}
        values = {
            "progress": progress.percentage,
            "inactive": len(agents & inactive_agents),
            "not_sent": sum(task.not_sent for task in tasks),
        }
        return {
            **values,
            "agents": len(agents),
            "total": progress.total,
            "class": measure.get_class(values[measure_key] if tasks else None),
        }

    communes = [
        {
            "id": commune.id,
            "name": commune.name,
            "path": get_path(outline["rings"]),
            "center": get_center(max(outline["rings"], key=len)),
            **describe(by_commune[commune.id]),
        }
        for commune, outline in drawn
    ]
    points = []
    if zone is not None:
        villages = {
            id: levels[id]
            for id in levels.zone(zone.id)
            if id in levels
            and levels[id].type == ADMINISTRATIVE_LEVEL_TYPE.VILLAGE
            and id in by_level
        }
        for position in LevelPosition.objects.filter(level_id__in=villages):
            x, y = project(position.longitude, position.latitude)
            level = villages[position.level_id]
            points.append(
                {
                    "id": level.id,
                    "name": level.name,
                    "x": x,
                    "y": y,
                    "approximate": position.status == LevelPosition.APPROXIMATE,
                    **describe(by_level[level.id]),
                }
            )
        points.sort(key=lambda point: point["name"])
        missing = len(villages) - len(points)
    return {
        "communes": communes,
        "points": points,
        "missing": missing if zone is not None else 0,
        "measure": measure,
        "measures": [
            {"key": key, "label": m.label, "current": key == measure_key}
            for key, m in MEASURES.items()
        ],
        **get_view_box([outline for _, outline in drawn]),
    }
