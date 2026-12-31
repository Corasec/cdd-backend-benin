from django.core.management.base import BaseCommand

from dashboard.maintenance.commands import FillPositions


class Command(BaseCommand):
    help = "Fill the missing positions of the localities. A known one never changes."

    def handle(self, *args, **options):
        command = FillPositions()
        count = sum(
            command.run(target, {}, write=True)[0] for target, _ in command.targets({})
        )
        self.stdout.write(f"Positions ajoutées : {count}")
