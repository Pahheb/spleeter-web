from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from api.models import DynamicMix, StaticMix, TaskStatus


class Command(BaseCommand):
    help = 'Report interrupted mix records while separation workers are stopped.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--workers-stopped',
            action='store_true',
            help='Confirm every separation worker for this database is stopped and mark running mixes failed.',
        )

    def handle(self, *args, **options):
        with transaction.atomic():
            for model in (StaticMix, DynamicMix):
                rows = model.objects.filter(status=TaskStatus.IN_PROGRESS, render__isnull=True)
                if options['workers_stopped']:
                    count = rows.update(
                        status=TaskStatus.ERROR,
                        date_finished=timezone.now(),
                        error='Separation was interrupted. Remove this failed mix and submit it again.',
                    )
                    action = 'marked failed'
                else:
                    count = rows.count()
                    action = 'in progress'
                self.stdout.write(f'{model.__name__}: {count} {action}')
