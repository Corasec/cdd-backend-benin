from django.core.management.base import BaseCommand, CommandError

from fieldwork.sync import copy_all


class Command(BaseCommand):
    help = "Copy to MySQL the work sent by the app 1.0.0. Nothing changes in CouchDB."

    def handle(self, *args, **options):
        result = copy_all()
        if result is None:
            self.stdout.write("Une autre copie est en cours.")
            return
        self.stdout.write(
            f"Agents copiés : {result.copied}, inchangés : {result.unchanged}, "
            f"en échec : {result.failures}"
        )
        if result.failures:
            raise CommandError("Voir les erreurs ci-dessus. La suite sera reprise.")
