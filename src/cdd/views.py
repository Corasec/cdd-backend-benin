from django.utils import translation
from django.views import i18n


def set_language(request):
    """Show the current page in another language.

    This address has no language: the one of the page is needed to find the page again.
    """
    language = translation.get_language_from_path(request.POST.get("next", ""))
    if language:
        translation.activate(language)
    return i18n.set_language(request)
