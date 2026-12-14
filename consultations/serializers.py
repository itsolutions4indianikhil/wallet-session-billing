from decimal import Decimal

from rest_framework import serializers

from accounts.serializers import ProviderSerializer, UserSerializer

from .models import BillingRecord, ConsultationSession


class ConsultationSessionSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    provider = ProviderSerializer(read_only=True)

    class Meta:
        model = ConsultationSession
        fields = [
            'id', 'user', 'provider', 'status', 'cost_per_minute',
            'started_at', 'ended_at', 'ended_by', 'end_reason',
            'billed_minutes', 'total_billed', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


class SessionCreateSerializer(serializers.ModelSerializer):
    cost_per_minute = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        min_value=Decimal('0.01'),
        required=False,
    )

    class Meta:
        model = ConsultationSession
        fields = ['cost_per_minute']


class AssignProviderSerializer(serializers.Serializer):
    provider_id = serializers.IntegerField()


class BillingRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = BillingRecord
        fields = ['id', 'minute_number', 'amount', 'created_at']
        read_only_fields = fields


class BillingResultSerializer(serializers.Serializer):
    session_id = serializers.IntegerField()
    status = serializers.CharField()
    minutes_billed = serializers.IntegerField()
    amount_billed = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_billed = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_billed_minutes = serializers.IntegerField()
    auto_ended = serializers.BooleanField()
