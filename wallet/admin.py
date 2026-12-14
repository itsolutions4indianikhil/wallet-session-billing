from django.contrib import admin

from .models import RechargeTransaction, Wallet, WalletEntry


@admin.register(Wallet)
class WalletAdmin(admin.ModelAdmin):
    list_display = ('user', 'balance', 'updated_at')
    search_fields = ('user__username',)


@admin.register(RechargeTransaction)
class RechargeTransactionAdmin(admin.ModelAdmin):
    list_display = ('reference', 'wallet', 'amount', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('reference', 'wallet__user__username')


@admin.register(WalletEntry)
class WalletEntryAdmin(admin.ModelAdmin):
    list_display = ('wallet', 'kind', 'amount', 'created_at')
    list_filter = ('kind',)
