import threading
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from wallet.models import Wallet, WalletEntry

from .models import BillingRecord, ConsultationSession
from . import services

User = get_user_model()
COST = Decimal('10.00')


def make_user(username, role=User.Role.USER):
    return User.objects.create_user(
        username=username, password='testpass123', role=role,
    )


def auth_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def fund(user, amount):
    wallet = Wallet.objects.get(user=user)
    wallet.balance = Decimal(amount)
    wallet.save(update_fields=['balance'])


def rewind_start(session, minutes):
    ConsultationSession.objects.filter(pk=session.pk).update(
        started_at=timezone.now() - timedelta(minutes=minutes, seconds=5),
    )


def set_started_seconds_ago(session, seconds):
    ConsultationSession.objects.filter(pk=session.pk).update(
        started_at=timezone.now() - timedelta(seconds=seconds),
    )


class SessionFlowTests(TestCase):
    def setUp(self):
        self.user = make_user('alice')
        self.provider = make_user('dr_smith', User.Role.PROVIDER)
        self.other_provider = make_user('dr_jones', User.Role.PROVIDER)
        self.user_client = auth_client(self.user)
        self.provider_client = auth_client(self.provider)
        fund(self.user, '100.00')

    def _create_session(self, client=None, **payload):
        return (client or self.user_client).post(
            '/api/sessions/', payload,
        )

    def _start_session(self):
        session = ConsultationSession.objects.filter(user=self.user).first()
        if session is None:
            self._create_session()
            session = ConsultationSession.objects.get(user=self.user)
        self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.provider.pk,
        })
        self.provider_client.post(f'/api/sessions/{session.pk}/accept/')
        response = self.user_client.post(f'/api/sessions/{session.pk}/start/')
        assert response.status_code == 200, response.data
        return session

    def test_happy_path_recharge_to_end(self):
        recharge = self.user_client.post('/api/wallet/recharge/', {
            'amount': '100.00',
        })
        self.assertEqual(recharge.status_code, 201)
        callback = APIClient().post('/api/wallet/recharge/callback/', {
            'reference': recharge.data['reference'],
            'status': 'success',
        })
        self.assertEqual(callback.status_code, 200)

        response = self._create_session()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'unassigned')
        session_id = response.data['id']

        response = self.user_client.post(
            f'/api/sessions/{session_id}/assign/',
            {'provider_id': self.provider.pk},
        )
        self.assertEqual(response.data['status'], 'assigned')

        response = self.provider_client.post(
            f'/api/sessions/{session_id}/accept/',
        )
        self.assertEqual(response.data['status'], 'accepted_by_provider')

        response = self.user_client.post(f'/api/sessions/{session_id}/start/')
        self.assertEqual(response.data['status'], 'in_progress')

        rewind_start(ConsultationSession.objects.get(pk=session_id), 2)
        response = self.user_client.post(f'/api/sessions/{session_id}/bill/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['minutes_billed'], 2)
        self.assertEqual(Decimal(response.data['amount_billed']), Decimal('20.00'))

        response = self.user_client.post(f'/api/sessions/{session_id}/end/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'completed')
        self.assertEqual(response.data['ended_by'], 'USER')
        self.assertEqual(response.data['end_reason'], 'user_request')

        session = ConsultationSession.objects.get(pk=session_id)
        self.assertEqual(session.billed_minutes, 2)
        self.assertEqual(session.total_billed, Decimal('20.00'))
        self.assertEqual(BillingRecord.objects.filter(session=session).count(), 2)

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('180.00'))
        billing_entry = WalletEntry.objects.get(
            wallet=self.user.wallet, kind='billing',
        )
        self.assertEqual(billing_entry.session_id, session_id)
        self.assertEqual(billing_entry.amount, Decimal('-20.00'))

    def test_provider_can_end_session(self):
        session = self._start_session()
        rewind_start(session, 1)
        response = self.provider_client.post(f'/api/sessions/{session.pk}/end/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['ended_by'], 'PROVIDER')
        self.assertEqual(response.data['end_reason'], 'provider_request')

    def test_start_requires_five_minutes_balance(self):
        fund(self.user, '49.99')
        self._create_session()
        session = ConsultationSession.objects.get(user=self.user)
        self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.provider.pk,
        })
        self.provider_client.post(f'/api/sessions/{session.pk}/accept/')
        response = self.user_client.post(f'/api/sessions/{session.pk}/start/')
        self.assertEqual(response.status_code, 400)
        session.refresh_from_db()
        self.assertEqual(session.status, 'accepted_by_provider')

    def test_wallet_runs_out_and_session_auto_ends(self):
        fund(self.user, '60.00')
        session = self._start_session()
        rewind_start(session, 7)
        response = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['minutes_billed'], 6)
        self.assertEqual(response.data['status'], 'completed')
        self.assertTrue(response.data['auto_ended'])

        session.refresh_from_db()
        self.assertEqual(session.ended_by, 'SYSTEM')
        self.assertEqual(session.end_reason, 'insufficient_balance')
        self.assertEqual(session.billed_minutes, 6)
        self.assertEqual(session.total_billed, Decimal('60.00'))

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('0.00'))
        self.assertGreaterEqual(self.user.wallet.balance, Decimal('0.00'))

    def test_partial_minutes_billed_before_auto_end(self):
        fund(self.user, '55.00')
        session = self._start_session()
        rewind_start(session, 6)
        response = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(response.data['minutes_billed'], 5)
        self.assertEqual(response.data['status'], 'completed')

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('5.00'))

    def test_invalid_state_transitions_return_400(self):
        session = ConsultationSession.objects.create(user=self.user)
        pk = session.pk

        response = self.user_client.post(f'/api/sessions/{pk}/start/')
        self.assertEqual(response.status_code, 400)

        response = self.provider_client.post(f'/api/sessions/{pk}/accept/')
        self.assertEqual(response.status_code, 404)

        response = self.user_client.post(f'/api/sessions/{pk}/end/')
        self.assertEqual(response.status_code, 400)

        self.user_client.post(f'/api/sessions/{pk}/assign/', {
            'provider_id': self.provider.pk,
        })
        response = self.provider_client.post(f'/api/sessions/{pk}/accept/')
        self.assertEqual(response.status_code, 200)
        response = self.provider_client.post(f'/api/sessions/{pk}/accept/')
        self.assertEqual(response.status_code, 400)

        response = self.user_client.post(f'/api/sessions/{pk}/assign/', {
            'provider_id': self.other_provider.pk,
        })
        self.assertEqual(response.status_code, 400)

    def test_duplicate_billing_does_not_double_charge(self):
        session = self._start_session()
        rewind_start(session, 3)

        first = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        second = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(first.data['minutes_billed'], 3)
        self.assertEqual(second.data['minutes_billed'], 0)

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('70.00'))
        self.assertEqual(
            BillingRecord.objects.filter(session=session).count(), 3,
        )
        self.assertEqual(
            WalletEntry.objects.filter(wallet=self.user.wallet).count(), 1,
        )

    def test_users_cannot_access_other_users_sessions(self):
        session = ConsultationSession.objects.create(user=self.user)
        other = make_user('bob')
        other_client = auth_client(other)

        self.assertEqual(
            other_client.get(f'/api/sessions/{session.pk}/').status_code, 404,
        )
        listed = other_client.get('/api/sessions/').data
        self.assertNotIn(session.pk, [s['id'] for s in listed])

    def test_provider_cannot_manage_other_providers_sessions(self):
        session = ConsultationSession.objects.create(user=self.user)
        self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.provider.pk,
        })

        other_client = auth_client(self.other_provider)
        for action in ['accept', 'end', 'bill', 'billing_records']:
            method = other_client.get if action == 'billing_records' \
                else other_client.post
            response = method(f'/api/sessions/{session.pk}/{action}/')
            self.assertEqual(response.status_code, 404, action)

        listed = other_client.get('/api/sessions/').data
        self.assertNotIn(session.pk, [s['id'] for s in listed])

    def test_user_cannot_have_multiple_active_sessions(self):
        response = self._create_session()
        self.assertEqual(response.status_code, 201)
        response = self._create_session()
        self.assertEqual(response.status_code, 400)

        session = ConsultationSession.objects.get(user=self.user)
        self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.provider.pk,
        })
        self.provider_client.post(f'/api/sessions/{session.pk}/accept/')
        self.user_client.post(f'/api/sessions/{session.pk}/start/')

        response = self._create_session()
        self.assertEqual(response.status_code, 400)

        self.user_client.post(f'/api/sessions/{session.pk}/end/')
        response = self._create_session()
        self.assertEqual(response.status_code, 201)

    def test_cost_per_minute_is_fixed_after_start(self):
        response = self._create_session(cost_per_minute='15.00')
        session_id = response.data['id']
        self.user_client.post(f'/api/sessions/{session_id}/assign/', {
            'provider_id': self.provider.pk,
        })
        self.provider_client.post(f'/api/sessions/{session_id}/accept/')
        self.user_client.post(f'/api/sessions/{session_id}/start/')

        rewind_start(ConsultationSession.objects.get(pk=session_id), 2)
        response = self.user_client.post(f'/api/sessions/{session_id}/bill/')
        self.assertEqual(Decimal(response.data['amount_billed']), Decimal('30.00'))

    def test_start_with_exact_minimum_balance(self):
        fund(self.user, '50.00')
        self._create_session()
        session = ConsultationSession.objects.get(user=self.user)
        self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.provider.pk,
        })
        self.provider_client.post(f'/api/sessions/{session.pk}/accept/')
        response = self.user_client.post(f'/api/sessions/{session.pk}/start/')
        self.assertEqual(response.status_code, 200)

    def test_completed_session_cannot_be_billed_again(self):
        session = self._start_session()
        rewind_start(session, 2)
        self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.user_client.post(f'/api/sessions/{session.pk}/end/')

        self.user.wallet.refresh_from_db()
        balance_after_end = self.user.wallet.balance

        response = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['minutes_billed'], 0)

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, balance_after_end)
        self.assertEqual(
            BillingRecord.objects.filter(session=session).count(), 2,
        )

    def test_billing_minute_boundaries(self):
        session = self._start_session()
        cases = [
            (30, 0), (59, 0), (60, 1), (90, 0),
            (120, 1), (150, 0), (180, 1),
        ]
        expected_total = 0
        for seconds, expected_now in cases:
            set_started_seconds_ago(session, seconds)
            result = services.bill_session(session)
            self.assertEqual(
                result['minutes_billed'], expected_now,
                f'elapsed={seconds}s',
            )
            expected_total += expected_now

        session.refresh_from_db()
        self.assertEqual(session.billed_minutes, expected_total)
        self.assertEqual(session.total_billed, COST * expected_total)

    def test_auto_end_when_balance_cannot_cover_first_minute(self):
        session = self._start_session()
        fund(self.user, '5.00')
        rewind_start(session, 1)
        response = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(response.data['minutes_billed'], 0)
        self.assertEqual(response.data['status'], 'completed')
        self.assertTrue(response.data['auto_ended'])

        self.user.wallet.refresh_from_db()
        self.assertEqual(self.user.wallet.balance, Decimal('5.00'))
        self.assertEqual(BillingRecord.objects.filter(session=session).count(), 0)

    def test_session_status_cannot_be_updated_directly(self):
        self._create_session()
        session = ConsultationSession.objects.get(user=self.user)
        response = self.user_client.patch(
            f'/api/sessions/{session.pk}/', {'status': 'completed'},
        )
        self.assertEqual(response.status_code, 405)
        session.refresh_from_db()
        self.assertEqual(session.status, 'unassigned')

    def test_assign_rejects_non_provider_and_unknown_id(self):
        self._create_session()
        session = ConsultationSession.objects.get(user=self.user)

        response = self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': self.user.pk,
        })
        self.assertEqual(response.status_code, 400)

        response = self.user_client.post(f'/api/sessions/{session.pk}/assign/', {
            'provider_id': 99999,
        })
        self.assertEqual(response.status_code, 400)

        response = self.user_client.post(f'/api/sessions/{session.pk}/assign/', {})
        self.assertEqual(response.status_code, 400)

    def test_actions_on_nonexistent_session_return_404(self):
        for action in ['accept', 'start', 'end', 'bill', 'billing_records']:
            method = self.user_client.get if action == 'billing_records' \
                else self.user_client.post
            response = method('/api/sessions/99999/' + action + '/')
            self.assertEqual(response.status_code, 404, action)

    def test_cannot_start_twice(self):
        session = self._start_session()
        response = self.user_client.post(f'/api/sessions/{session.pk}/start/')
        self.assertEqual(response.status_code, 400)

    def test_bill_unstarted_session_returns_zeros(self):
        self._create_session()
        session = ConsultationSession.objects.get(user=self.user)
        response = self.user_client.post(f'/api/sessions/{session.pk}/bill/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['minutes_billed'], 0)

    def test_session_create_rejects_invalid_cost(self):
        for bad in ['0', '-5', 'abc']:
            response = self._create_session(cost_per_minute=bad)
            self.assertEqual(response.status_code, 400, bad)

    def test_provider_role_cannot_create_session(self):
        response = auth_client(self.provider).post('/api/sessions/', {})
        self.assertEqual(response.status_code, 403)

    def test_session_requires_authentication(self):
        self.assertEqual(APIClient().get('/api/sessions/').status_code, 401)


class ConcurrentBillingTests(TransactionTestCase):
    def test_concurrent_bill_requests_deduct_once(self):
        user = make_user('carol')
        provider = make_user('dr_concurrent', User.Role.PROVIDER)
        fund(user, '100.00')
        session = services.create_session(user)
        services.assign_provider(session, provider)
        services.accept_session(session, provider)
        services.start_session(session, user)
        rewind_start(session, 4)

        errors = []

        def bill():
            try:
                services.bill_session(session)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=bill) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        self.assertEqual(errors, [])
        session.refresh_from_db()
        user.wallet.refresh_from_db()
        self.assertEqual(session.billed_minutes, 4)
        self.assertEqual(session.total_billed, Decimal('40.00'))
        self.assertEqual(user.wallet.balance, Decimal('60.00'))
        self.assertEqual(
            BillingRecord.objects.filter(session=session).count(), 4,
        )
