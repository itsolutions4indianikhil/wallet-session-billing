from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


ACTIVE_SESSION_STATUSES = [
    'unassigned',
    'assigned',
    'accepted_by_provider',
    'in_progress',
]


class ConsultationSession(models.Model):
    class Status(models.TextChoices):
        UNASSIGNED = 'unassigned', 'Unassigned'
        ASSIGNED = 'assigned', 'Assigned'
        ACCEPTED = 'accepted_by_provider', 'Accepted by Provider'
        IN_PROGRESS = 'in_progress', 'In Progress'
        COMPLETED = 'completed', 'Completed'

    class EndedBy(models.TextChoices):
        USER = 'USER', 'User'
        PROVIDER = 'PROVIDER', 'Provider'
        SYSTEM = 'SYSTEM', 'System'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='consultation_sessions',
    )
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='provider_sessions',
    )
    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.UNASSIGNED,
    )
    cost_per_minute = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal(settings.CONSULTATION_COST_PER_MINUTE),
    )
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(
        max_length=10,
        choices=EndedBy.choices,
        null=True,
        blank=True,
    )
    end_reason = models.CharField(max_length=50, blank=True)
    billed_minutes = models.PositiveIntegerField(default=0)
    total_billed = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['user'],
                condition=Q(status__in=ACTIVE_SESSION_STATUSES),
                name='one_active_session_per_user',
            ),
            models.CheckConstraint(
                condition=Q(cost_per_minute__gt=0),
                name='session_cost_per_minute_positive',
            ),
            models.CheckConstraint(
                condition=Q(total_billed__gte=0),
                name='session_total_billed_non_negative',
            ),
        ]
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['provider', 'status']),
        ]

    def __str__(self):
        return f'Session {self.pk} ({self.status})'


class BillingRecord(models.Model):
    session = models.ForeignKey(
        ConsultationSession,
        on_delete=models.CASCADE,
        related_name='billing_records',
    )
    minute_number = models.PositiveIntegerField()
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'minute_number'],
                name='unique_billing_minute_per_session',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='billing_record_amount_positive',
            ),
        ]
        ordering = ['session', 'minute_number']

    def __str__(self):
        return f'Session {self.session_id} minute {self.minute_number}'
