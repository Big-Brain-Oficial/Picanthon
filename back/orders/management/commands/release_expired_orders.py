from django.core.management.base import BaseCommand

from orders.services import RELEASE_BATCH_SIZE, release_expired_orders


class Command(BaseCommand):
    help = "Cancel unpaid orders whose reservation expired and return their stock."

    def handle(self, *args, **options):
        total = 0
        while True:
            released = release_expired_orders()
            total += released
            if released < RELEASE_BATCH_SIZE:
                break
        self.stdout.write(self.style.SUCCESS(f"Released {total} expired orders."))
