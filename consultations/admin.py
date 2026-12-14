from django.contrib import admin

from .models import BillingRecord, ConsultationSession


@admin.register(ConsultationSession)
class ConsultationSessionAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'user', 'provider', 'status', 'cost_per_minute',
        'billed_minutes', 'total_billed', 'ended_by', 'end_reason',
    )
    list_filter = ('status', 'ended_by')
    search_fields = ('user__username', 'provider__username')


@admin.register(BillingRecord)
class BillingRecordAdmin(admin.ModelAdmin):
    list_display = ('session', 'minute_number', 'amount', 'created_at')
    search_fields = ('session__user__username',)
