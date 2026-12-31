from django.core.management.base import BaseCommand

from process_manager.comparison import compare_facilitators, compare_process


class Command(BaseCommand):
    help = "Compare MySQL and CouchDB. Read only: nothing is ever changed."

    def handle(self, *args, **options):
        count = 0
        for compare in (compare_process, compare_facilitators):
            for message in compare():
                count += 1
                self.stdout.write(f"- {message}")
        self.stdout.write(f"Différences : {count}")
