from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .serializers import (
    RechargeCallbackSerializer,
    RechargeInitiateSerializer,
    RechargeTransactionSerializer,
    WalletSerializer,
)


class WalletBalanceView(generics.RetrieveAPIView):
    serializer_class = WalletSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_object(self):
        return services.get_or_create_wallet(self.request.user)


class RechargeInitiateView(APIView):
    def post(self, request):
        serializer = RechargeInitiateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge = services.initiate_recharge(
            request.user, serializer.validated_data['amount'],
        )
        return Response(
            RechargeTransactionSerializer(recharge).data,
            status=status.HTTP_201_CREATED,
        )


class RechargeCallbackView(APIView):
    """Mock provider webhook. In production this would be authenticated
    with a provider signature; here the unique reference acts as the
    secret and callbacks are idempotent by design."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = RechargeCallbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge = services.process_recharge_callback(
            serializer.validated_data['reference'],
            serializer.validated_data['status'],
        )
        return Response(RechargeTransactionSerializer(recharge).data)
