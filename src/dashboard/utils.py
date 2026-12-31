import re
import unicodedata


def structure_the_words(word):
    return (" ").join(re.findall(r"[A-Z][^A-Z]*|[^A-Z]+", word)).lower().capitalize()


def strip_accents(s):
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )
