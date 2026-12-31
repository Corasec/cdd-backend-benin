# Langues du tableau de bord

Le tableau de bord s'affiche en français ou en anglais. L'application mobile et les données
(tâches, phases, localités, formulaires) restent en français.

Pour ajouter un texte :

1. l'écrire en français, avec `{% translate "…" %}` dans un gabarit, `gettext` dans une
   fonction ou `gettext_lazy` ailleurs ; pour un script, l'ajouter à `layouts/texts.html` ;
2. depuis `src/` : `python manage.py makemessages -l fr -l en --no-location --ignore "venv/*"` ;
3. compléter `msgstr` dans les deux fichiers `django.po` (en français, recopier le texte) et
   retirer les mentions `fuzzy` ;
4. `python manage.py compilemessages --ignore "venv/*"`, puis enregistrer les `.po` et les `.mo`.

`tests/test_languages.py` signale un texte oublié ou un fichier `.mo` périmé.
