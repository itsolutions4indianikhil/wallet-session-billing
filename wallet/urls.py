from django.urls import path

from .views import (
    RechargeCallbackView,
    RechargeInitiateView,
    WalletBalanceView,
)

urlpatterns = [
    path('', WalletBalanceView.as_view(), name='wallet-balance'),
    path('recharge/', RechargeInitiateView.as_view(), name='recharge-initiate'),
    path('recharge/callback/', RechargeCallbackView.as_view(), name='recharge-callback'),
]
