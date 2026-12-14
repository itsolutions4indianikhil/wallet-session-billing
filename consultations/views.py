from django.contrib.auth import get_user_model
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from . import services
from .models import ConsultationSession
from .serializers import (
    AssignProviderSerializer,
    BillingRecordSerializer,
    BillingResultSerializer,
    ConsultationSessionSerializer,
    SessionCreateSerializer,
)

User = get_user_model()


class ConsultationSessionViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    def get_serializer_class(self):
        if self.action == 'create':
            return SessionCreateSerializer
        return ConsultationSessionSerializer

    def get_queryset(self):
        user = self.request.user
        if user.role == User.Role.PROVIDER:
            return ConsultationSession.objects.filter(
                provider=user,
            ).select_related('user', 'provider')
        return ConsultationSession.objects.filter(
            user=user,
        ).select_related('user', 'provider')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = services.create_session(
            request.user,
            serializer.validated_data.get('cost_per_minute'),
        )
        return Response(
            ConsultationSessionSerializer(session).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post'])
    def assign(self, request, pk=None):
        session = self.get_object()
        if session.user_id != request.user.pk:
            raise PermissionDenied('Only the session owner can assign a provider.')

        serializer = AssignProviderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            provider = User.objects.get(pk=serializer.validated_data['provider_id'])
        except User.DoesNotExist:
            raise ValidationError({'provider_id': 'Provider not found.'})

        session = services.assign_provider(session, provider)
        return Response(ConsultationSessionSerializer(session).data)

    @action(detail=True, methods=['post'])
    def accept(self, request, pk=None):
        session = self.get_object()
        session = services.accept_session(session, request.user)
        return Response(ConsultationSessionSerializer(session).data)

    @action(detail=True, methods=['post'])
    def start(self, request, pk=None):
        session = self.get_object()
        session = services.start_session(session, request.user)
        return Response(ConsultationSessionSerializer(session).data)

    @action(detail=True, methods=['post'])
    def end(self, request, pk=None):
        session = self.get_object()
        session = services.end_session(session, request.user)
        return Response(ConsultationSessionSerializer(session).data)

    @action(detail=True, methods=['post'])
    def bill(self, request, pk=None):
        session = self.get_object()
        result = services.bill_session(session)
        return Response(BillingResultSerializer(result).data)

    @action(detail=True, methods=['get'])
    def billing_records(self, request, pk=None):
        session = self.get_object()
        records = session.billing_records.all()
        return Response(BillingRecordSerializer(records, many=True).data)
