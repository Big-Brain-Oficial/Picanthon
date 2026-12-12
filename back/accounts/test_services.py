from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

User = get_user_model()


class UserModelTests(TestCase):
    def test_create_user_normalizes_email_and_hashes_password(self):
        user = User.objects.create_user(email="  Alice@Example.COM ", password="S3cure-pass!")
        self.assertEqual(user.email, "alice@example.com")
        self.assertNotEqual(user.password, "S3cure-pass!")
        self.assertTrue(user.check_password("S3cure-pass!"))

    def test_create_user_never_grants_privileges(self):
        user = User.objects.create_user(
            email="bob@example.com", password="x", is_staff=True, is_superuser=True
        )
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_new_user_defaults(self):
        user = User(email="carol@example.com")
        self.assertFalse(user.is_staff)
        self.assertTrue(user.is_active)
        self.assertEqual(user.shipping_address, "")

    def test_email_is_unique_case_insensitively(self):
        User.objects.create_user(email="dave@example.com", password="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user(email="DAVE@example.com", password="x")
        self.assertEqual(User.objects.count(), 1)

    def test_raw_update_cannot_bypass_case_insensitive_uniqueness(self):
        User.objects.create_user(email="erin@example.com", password="x")
        other = User.objects.create_user(email="frank@example.com", password="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=other.pk).update(email="ERIN@example.com")

    def test_login_with_any_email_casing(self):
        User.objects.create_user(email="gina@example.com", password="S3cure-pass!")
        self.assertIsNotNone(authenticate(username="GINA@Example.com", password="S3cure-pass!"))
        self.assertIsNone(authenticate(username="gina@example.com", password="wrong"))

    def test_shipping_address_length_enforced_in_database(self):
        user = User.objects.create_user(email="hank@example.com", password="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.filter(pk=user.pk).update(shipping_address="x" * 501)

    def test_create_superuser_is_staff(self):
        admin = User.objects.create_superuser(email="root@example.com", password="x")
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
