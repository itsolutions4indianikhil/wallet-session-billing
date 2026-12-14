from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from common.utils import run_with_lock_retry
from wallet.models import Wallet, WalletEntry

from .models import ACTIVE_SESSION_STATUSES, BillingRecord, ConsultationSession


def create_session(user, cost_per_minute=None):
    if user.role != user.Role.USER:
        raise PermissionDenied('Only users can create consultation sessions.')

    has_active = ConsultationSession.objects.filter(
        user=user,
        status__in=ACTIVE_SESSION_STATUSES,
    ).exists()
    if has_active:
        raise ValidationError(
            {'detail': 'You already have an active consultation session.'},
        )

    try:
        with transaction.atomic():
            return ConsultationSession.objects.create(
                user=user,
                cost_per_minute=(
                    cost_per_minute
                    if cost_per_minute is not None
                    else Decimal(settings.CONSULTATION_COST_PER_MINUTE)
                ),
            )
    except IntegrityError:
        raise ValidationError(
            {'detail': 'You already have an active consultation session.'},
        )


def assign_provider(session, provider):
    with transaction.atomic():
        session = ConsultationSession.objects.select_for_update().get(
            pk=session.pk,
        )
        if session.status != ConsultationSession.Status.UNASSIGNED:
            raise ValidationError(
                {'detail': f'Cannot assign a provider to a session in status '
                 f'"{session.status}".'},
            )
        if provider.role != provider.Role.PROVIDER:
            raise ValidationError(
                {'detail': 'The selected user is not a provider.'},
            )
        if provider.pk == session.user_id:
            raise ValidationError(
                {'detail': 'A user cannot be their own provider.'},
            )

        session.provider = provider
        session.status = ConsultationSession.Status.ASSIGNED
        session.save(update_fields=['provider', 'status', 'updated_at'])
    return session


def accept_session(session, provider):
    with transaction.atomic():
        session = ConsultationSession.objects.select_for_update().get(
            pk=session.pk,
        )
        if session.status != ConsultationSession.Status.ASSIGNED:
            raise ValidationError(
                {'detail': f'Cannot accept a session in status '
                 f'"{session.status}".'},
            )
        if session.provider_id != provider.pk:
            raise PermissionDenied('This session is not assigned to you.')

        session.status = ConsultationSession.Status.ACCEPTED
        session.save(update_fields=['status', 'updated_at'])
    return session


def start_session(session, user):
    with transaction.atomic():
        session = ConsultationSession.objects.select_for_update().get(
            pk=session.pk,
        )
        if session.user_id != user.pk:
            raise PermissionDenied('Only the session owner can start it.')
        if session.status != ConsultationSession.Status.ACCEPTED:
            raise ValidationError(
                {'detail': f'Cannot start a session in status '
                 f'"{session.status}".'},
            )

        wallet = Wallet.objects.select_for_update().get(user_id=user.pk)
        required = session.cost_per_minute * settings.MINIMUM_START_MINUTES
        if wallet.balance < required:
            raise ValidationError(
                {'detail': 'Insufficient wallet balance. At least '
                 f'{settings.MINIMUM_START_MINUTES} minutes of balance is '
                 'required.'},
            )

        session.status = ConsultationSession.Status.IN_PROGRESS
        session.started_at = timezone.now()
        session.save(update_fields=['status', 'started_at', 'updated_at'])
    return session


def _billable_minutes(session, now):
    elapsed = int((now - session.started_at).total_seconds() // 60)
    return max(0, elapsed - session.billed_minutes)


def _auto_end_for_insufficient_balance(session, now):
    session.status = ConsultationSession.Status.COMPLETED
    session.ended_at = now
    session.ended_by = ConsultationSession.EndedBy.SYSTEM
    session.end_reason = 'insufficient_balance'


def bill_session(session):
    """Bill all complete elapsed minutes that the wallet can cover.

    If unpaid billable minutes remain, the session is ended automatically
    with ended_by=SYSTEM and end_reason=insufficient_balance.
    """
    return run_with_lock_retry(_bill_session_once, session)


def _bill_session_once(session):
    now = timezone.now()
    try:
        with transaction.atomic():
            session = ConsultationSession.objects.select_for_update().get(
                pk=session.pk,
            )
            if (
                session.status != ConsultationSession.Status.IN_PROGRESS
                or session.started_at is None
            ):
                return _billing_summary(session, 0, Decimal('0.00'))

            pending = _billable_minutes(session, now)
            if pending == 0:
                return _billing_summary(session, 0, Decimal('0.00'))

            wallet = Wallet.objects.select_for_update().get(
                user_id=session.user_id,
            )
            affordable = int(wallet.balance / session.cost_per_minute)
            bill_count = min(pending, affordable)
            amount = session.cost_per_minute * bill_count

            if bill_count:
                BillingRecord.objects.bulk_create([
                    BillingRecord(
                        session=session,
                        minute_number=session.billed_minutes + i + 1,
                        amount=session.cost_per_minute,
                    )
                    for i in range(bill_count)
                ])
                wallet.balance -= amount
                wallet.save(update_fields=['balance', 'updated_at'])
                WalletEntry.objects.create(
                    wallet=wallet,
                    kind=WalletEntry.Kind.BILLING,
                    amount=-amount,
                    session=session,
                    description=(
                        f'Session {session.pk} billing '
                        f'({bill_count} minute(s))'
                    ),
                )
                session.billed_minutes += bill_count
                session.total_billed += amount

            if pending > bill_count:
                _auto_end_for_insufficient_balance(session, now)

            session.save()
            return _billing_summary(session, bill_count, amount)
    except IntegrityError:
        # A concurrent billing request already recorded these minutes.
        session.refresh_from_db()
        return _billing_summary(session, 0, Decimal('0.00'))


def _billing_summary(session, billed_now, amount):
    return {
        'session_id': session.pk,
        'status': session.status,
        'minutes_billed': billed_now,
        'amount_billed': amount,
        'total_billed': session.total_billed,
        'total_billed_minutes': session.billed_minutes,
        'auto_ended': session.status == ConsultationSession.Status.COMPLETED
        and session.ended_by == ConsultationSession.EndedBy.SYSTEM,
    }


def end_session(session, actor):
    """End a session on behalf of the user or the assigned provider.
    Bills any pending minutes first; the session may already have been
    auto-ended by the billing step."""
    if session.status != ConsultationSession.Status.IN_PROGRESS:
        raise ValidationError(
            {'detail': f'Cannot end a session in status "{session.status}".'},
        )
    if actor.pk not in (session.user_id, session.provider_id):
        raise PermissionDenied('You are not a party to this session.')

    bill_session(session)

    with transaction.atomic():
        session = ConsultationSession.objects.select_for_update().get(
            pk=session.pk,
        )
        if session.status != ConsultationSession.Status.IN_PROGRESS:
            return session

        session.status = ConsultationSession.Status.COMPLETED
        session.ended_at = timezone.now()
        session.ended_by = actor.role
        session.end_reason = (
            'user_request'
            if actor.pk == session.user_id
            else 'provider_request'
        )
        session.save(update_fields=[
            'status', 'ended_at', 'ended_by', 'end_reason', 'updated_at',
        ])
    return session
