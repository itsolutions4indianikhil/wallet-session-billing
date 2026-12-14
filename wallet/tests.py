import threading
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from . import services
from .models import RechargeTransaction, Wallet, WalletEntry

User = get_user_model()


def make_user(username, role=User.Role.USER):
    return User.objects.create_user(username=username, password='testpass123', role=role)


def auth_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class WalletTests(TestCase):
    def setUp(self):
        self.user = make_user('alice')
        self.client = auth_client(self.user)

    def test_wallet_created_on_registration(self):
        self.assertTrue(Wallet.objects.filter(user=self.user).exists())

    def test_get_balance(self):
        response = self.client.get('/api/wallet/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Decimal(response.data['balance']), Decimal('0.00'))

    def test_balance_requires_auth(self):
        self.assertEqual(APIClient().get('/api/wallet/').status_code, 401)

    def test_recharge_above_maximum_rejected(self):
        response = self.client.post(
            '/api/wallet/recharge/', {'amount': '999999.99'},
        )
        self.assertEqual(response.status_code, 400)

    def test_recharge_non_numeric_rejected(self):
        response = self.client.post(
            '/api/wallet/recharge/', {'amount': 'not-a-number'},
        )
        self.assertEqual(response.status_code, 400)

    def test_callback_missing_fields_rejected(self):
        response = APIClient().post('/api/wallet/recharge/callback/', {})
        self.assertEqual(response.status_code, 400)

    def test_callback_pending_status_rejected(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
        )
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.reference,
            'status': 'pending',
        })
        self.assertEqual(response.status_code, 400)
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('0.00'))

    def test_wallet_balance_never_negative_at_db_level(self):
        self.user.wallet.balance = Decimal('-1.00')
        with self.assertRaises(IntegrityError):
            self.user.wallet.save()

    def test_initiate_recharge(self):
        response = self.client.post('/api/wallet/recharge/', {'amount': '50.00'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'pending')
        self.assertTrue(response.data['reference'])
        self.assertEqual(
            RechargeTransaction.objects.get(
                reference=response.data['reference'],
            ).amount,
            Decimal('50.00'),
        )

    def test_recharge_below_minimum_rejected(self):
        response = self.client.post('/api/wallet/recharge/', {'amount': '0.50'})
        self.assertEqual(response.status_code, 400)

    def test_successful_callback_credits_wallet(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
        )
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.reference,
            'status': 'success',
        })
        self.assertEqual(response.status_code, 200)
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('50.00'))
        self.assertTrue(WalletEntry.objects.filter(
            wallet=self.user.wallet, kind='recharge', amount=Decimal('50.00'),
        ).exists())

    def test_duplicate_success_callback_credits_once(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
        )
        payload = {'reference': recharge.reference, 'status': 'success'}
        APIClient().post('/api/wallet/recharge/callback/', payload)
        APIClient().post('/api/wallet/recharge/callback/', payload)
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('50.00'))
        self.assertEqual(
            WalletEntry.objects.filter(wallet=self.user.wallet).count(), 1,
        )

    def test_callback_unknown_reference(self):
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': 'does-not-exist',
            'status': 'success',
        })
        self.assertEqual(response.status_code, 400)

    def test_callback_invalid_status(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
        )
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.reference,
            'status': 'bogus',
        })
        self.assertEqual(response.status_code, 400)

    def test_failed_callback_marks_failed_no_credit(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
        )
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.reference,
            'status': 'failed',
        })
        self.assertEqual(response.status_code, 200)
        recharge.refresh_from_db()
        self.assertEqual(recharge.status, 'failed')
        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('0.00'))

    def test_callback_on_failed_recharge_rejected(self):
        recharge = RechargeTransaction.objects.create(
            wallet=self.user.wallet, amount=Decimal('50.00'),
            status='failed',
        )
        response = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.reference,
            'status': 'success',
        })
        self.assertEqual(response.status_code, 400)


class ConcurrentCallbackTests(TransactionTestCase):
    def test_concurrent_success_callbacks_credit_once(self):
        user = make_user('dave')
        recharge = RechargeTransaction.objects.create(
            wallet=user.wallet, amount=Decimal('50.00'),
        )

        errors = []

        def callback():
            try:
                services.process_recharge_callback(recharge.reference, 'success')
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=callback) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        self.assertEqual(errors, [])
        user.wallet.refresh_from_db()
        self.assertEqual(user.wallet.balance, Decimal('50.00'))
        self.assertEqual(
            WalletEntry.objects.filter(wallet=user.wallet).count(), 1,
        )
        recharge.refresh_from_db()
        self.assertEqual(recharge.status, 'success')
