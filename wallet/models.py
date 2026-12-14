import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class Wallet(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wallet',
    )
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(balance__gte=0),
                name='wallet_balance_non_negative',
            ),
        ]

    def __str__(self):
        return f'Wallet({self.user.username})'


class RechargeTransaction(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        SUCCESS = 'success', 'Success'
        FAILED = 'failed', 'Failed'

    wallet = models.ForeignKey(
        Wallet,
        on_delete=models.CASCADE,
        related_name='recharges',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reference = models.CharField(max_length=64, unique=True, default=uuid.uuid4)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='recharge_amount_positive',
            ),
        ]

    def __str__(self):
        return f'Recharge {self.reference} ({self.status})'


class WalletEntry(models.Model):
    class Kind(models.TextChoices):
        RECHARGE = 'recharge', 'Recharge'
        BILLING = 'billing', 'Session Billing'

    wallet = models.ForeignKey(
        Wallet,
        on_delete=models.CASCADE,
        related_name='entries',
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    recharge = models.ForeignKey(
        RechargeTransaction,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='entries',
    )
    session = models.ForeignKey(
        'consultations.ConsultationSession',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='wallet_entries',
    )
    description = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # One ledger entry per recharge; billing entries have
            # recharge=NULL and are unaffected (NULLs are distinct).
            models.UniqueConstraint(
                fields=['recharge'],
                name='unique_entry_per_recharge',
            ),
        ]

    def __str__(self):
        return f'{self.kind} {self.amount} on {self.wallet_id}'
