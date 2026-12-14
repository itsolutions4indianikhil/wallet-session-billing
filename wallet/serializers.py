from decimal import Decimal

from django.conf import settings
from rest_framework import serializers

from .models import RechargeTransaction, Wallet


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ['id', 'balance', 'updated_at']
        read_only_fields = fields


class RechargeInitiateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal(settings.MIN_RECHARGE_AMOUNT),
    )

    def validate_amount(self, value):
        if value > Decimal(settings.MAX_RECHARGE_AMOUNT):
            raise serializers.ValidationError('Amount exceeds the maximum allowed.')
        return value


class RechargeTransactionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RechargeTransaction
        fields = ['id', 'amount', 'reference', 'status', 'created_at', 'updated_at']
        read_only_fields = fields


class RechargeCallbackSerializer(serializers.Serializer):
    reference = serializers.CharField(max_length=64)
    status = serializers.ChoiceField(choices=['success', 'failed'])
