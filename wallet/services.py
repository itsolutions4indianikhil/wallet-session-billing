import uuid

from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError

from common.utils import run_with_lock_retry

from .models import RechargeTransaction, Wallet, WalletEntry


def get_or_create_wallet(user):
    wallet, _ = Wallet.objects.get_or_create(user=user)
    return wallet


def initiate_recharge(user, amount):
    wallet = get_or_create_wallet(user)
    recharge = RechargeTransaction.objects.create(
        wallet=wallet,
        amount=amount,
        reference=uuid.uuid4().hex,
    )
    return recharge


def process_recharge_callback(reference, status):
    """Apply a mock provider callback. Idempotent: a repeated success
    callback returns the existing transaction without crediting again."""
    valid_statuses = (
        RechargeTransaction.Status.SUCCESS,
        RechargeTransaction.Status.FAILED,
    )
    if status not in valid_statuses:
        raise ValidationError({'status': 'Status must be success or failed.'})

    def _apply():
        try:
            with transaction.atomic():
                recharge = RechargeTransaction.objects.select_for_update().get(
                    reference=reference,
                )

                if recharge.status == RechargeTransaction.Status.SUCCESS:
                    return recharge

                if recharge.status == RechargeTransaction.Status.FAILED:
                    raise ValidationError(
                        {'status': 'Recharge has already failed.'},
                    )

                if status == RechargeTransaction.Status.FAILED:
                    recharge.status = RechargeTransaction.Status.FAILED
                    recharge.save(update_fields=['status', 'updated_at'])
                    return recharge

                wallet = Wallet.objects.select_for_update().get(
                    pk=recharge.wallet_id,
                )
                wallet.balance += recharge.amount
                wallet.save(update_fields=['balance', 'updated_at'])
                WalletEntry.objects.create(
                    wallet=wallet,
                    kind=WalletEntry.Kind.RECHARGE,
                    amount=recharge.amount,
                    recharge=recharge,
                    description=f'Recharge {recharge.reference}',
                )
                recharge.status = RechargeTransaction.Status.SUCCESS
                recharge.save(update_fields=['status', 'updated_at'])
                return recharge
        except RechargeTransaction.DoesNotExist:
            raise ValidationError({'reference': 'Unknown recharge reference.'})
        except IntegrityError:
            # A concurrent callback already credited this recharge.
            return RechargeTransaction.objects.get(reference=reference)

    return run_with_lock_retry(_apply)
