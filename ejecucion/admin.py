from django.contrib import admin

from .models import CuentaBroker, EventoInbox, EventoOutbox


class SoloLecturaAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CuentaBroker)
class CuentaBrokerAdmin(admin.ModelAdmin):
    # datos_registro se excluye: contiene documento y fecha de nacimiento.
    exclude = ('datos_registro',)
    list_display = ('usuario_id', 'estado', 'estado_alpaca', 'alpaca_account_id', 'intentos', 'proximo_intento_en')
    list_filter = ('estado',)
    search_fields = ('usuario_id', 'alpaca_account_id')
    readonly_fields = ('creado_en', 'actualizado_en')


@admin.register(EventoInbox)
class EventoInboxAdmin(SoloLecturaAdmin):
    list_display = ('event_id', 'tipo', 'procesado_en')
    list_filter = ('tipo',)


@admin.register(EventoOutbox)
class EventoOutboxAdmin(SoloLecturaAdmin):
    list_display = ('event_id', 'tipo', 'creado_en', 'publicado_en')
    list_filter = ('tipo',)
