from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import ConsultationSessionViewSet

router = DefaultRouter()
router.register('', ConsultationSessionViewSet, basename='session')

urlpatterns = [
    path('', include(router.urls)),
]
