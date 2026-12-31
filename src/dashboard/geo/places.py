"""Approximate positions of the localities, found by name in public sources.

communes.json holds, for each commune, its outline and the public places inside it. A
name is only looked for in its own commune.
"""

import json
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Optional

from django.utils.translation import gettext

from cdd.constants import ADMINISTRATIVE_LEVEL_TYPE
from dashboard.utils import strip_accents

FILE = Path(__file__).with_name("communes.json")
SAME_PLACE_KM = 5  # two places closer than this are the same one
FAR_KM = 30  # from a village to its arrondissement
SIMILAR = 0.85
LEVEL_TYPES = (
    ADMINISTRATIVE_LEVEL_TYPE.COMMUNE,
    ADMINISTRATIVE_LEVEL_TYPE.ARRONDISSEMENT,
    ADMINISTRATIVE_LEVEL_TYPE.VILLAGE,
)
# the same sound is written in several ways
SOUNDS = [
    ("OU", "U"),
    ("W", "U"),
    ("CK", "K"),
    ("C", "K"),
    ("Q", "K"),
    ("PH", "F"),
    ("DJ", "J"),
    ("GN", "N"),
    ("Y", "I"),
    ("H", ""),
]


class Place(NamedTuple):
    latitude: float
    longitude: float
    source: str
    rank: int  # 2: chief town
    names: list


class Match(NamedTuple):
    place: Optional[Place]  # None: not sure enough
    reason: str


@lru_cache(maxsize=1)
def read_file():
    data = json.loads(FILE.read_text(encoding="utf-8"))
    for commune in data["communes"].values():
        commune["places"] = [Place(*place) for place in commune["places"]]
    return data


def get_commune(name):
    return read_file()["communes"].get(get_key(name))


def get_key(name):
    return re.sub(r"[^A-Z0-9]", "", strip_accents(name).upper())


def get_sound(name):
    sound = get_key(name)
    for written, heard in SOUNDS:
        sound = sound.replace(written, heard)
    return re.sub(r"(.)\1+", r"\1", sound)


def without_number(name):
    """KANDI 2 -> KANDI: the parts of a town are next to each other."""
    return re.sub(r"\s+(\d+|I{1,3}|IV|V)$", "", name.strip().upper())


def get_distance(a, b):
    """In km, between two objects with a latitude and a longitude."""
    lat1, lat2 = math.radians(a.latitude), math.radians(b.latitude)
    lng = math.radians(b.longitude - a.longitude)
    half = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(lng / 2) ** 2
    )
    return 2 * 6371 * math.asin(math.sqrt(half))


def are_together(places):
    return all(get_distance(places[0], place) <= SAME_PLACE_KM for place in places)


def search(name, places):
    """(places with this name, True if the name is really the same)."""
    short = without_number(name)
    for convert, text in [(get_key, name), (get_key, short), (get_sound, short)]:
        wanted = convert(text)
        found = [p for p in places if wanted in map(convert, p.names)]
        if wanted and found:
            return found, True
    wanted = get_sound(short)
    return [
        place
        for place in places
        if any(
            SequenceMatcher(None, wanted, get_sound(other)).ratio() >= SIMILAR
            for other in place.names
        )
    ], False


def find_place(level, places, same_names=1, arrondissement=None):
    """Match of one locality among the places of its commune."""
    found, same = search(level.name, places)
    if not found:
        return Match(None, gettext("introuvable"))
    names = ", ".join(sorted({place.names[0] for place in found})[:3])
    if not same:
        return Match(
            None, gettext("nom seulement ressemblant : {names}").format(names=names)
        )
    if same_names > 1:
        return Match(None, gettext("plusieurs localités de la commune ont ce nom"))
    if level.type != ADMINISTRATIVE_LEVEL_TYPE.VILLAGE and not are_together(found):
        # the chief town rather than a hamlet with the same name
        highest = max(place.rank for place in found)
        found = [place for place in found if place.rank == highest]
    if not are_together(found):
        return Match(
            None,
            gettext("{count} lieux possibles, éloignés l'un de l'autre").format(
                count=len(found)
            ),
        )
    if arrondissement and get_distance(found[0], arrondissement) > FAR_KM:
        return Match(None, gettext("lieu trop loin de son arrondissement"))
    return Match(found[0], "")


def match_commune(commune, levels):
    """[(locality, Match)] of a commune and of everything below it."""
    data = get_commune(commune.name)
    zone = [levels[id] for id in levels.zone(commune.id) if id in levels]
    zone = [level for level in zone if level.type in LEVEL_TYPES]
    # the arrondissements first: they help to place the villages
    zone.sort(key=lambda level: (LEVEL_TYPES.index(level.type), level.name))
    if data is None:
        return [(level, Match(None, "commune inconnue")) for level in zone]
    counts = Counter((level.type, get_key(level.name)) for level in zone)
    placed, result = {}, []
    for level in zone:
        match = find_place(
            level,
            data["places"],
            counts[level.type, get_key(level.name)],
            placed.get(level.parent_id) if level.type == LEVEL_TYPES[-1] else None,
        )
        placed[level.id] = match.place
        result.append((level, match))
    return result
