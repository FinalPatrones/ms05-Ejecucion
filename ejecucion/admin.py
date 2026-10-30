from django.contrib import admin

from .models import CuentaBroker, InboxEvento, OutboxEvento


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


@admin.register(InboxEvento)
class InboxEventoAdmin(SoloLecturaAdmin):
    list_display = ('event_id', 'tipo', 'recibido_en')
    list_filter = ('tipo',)


@admin.register(OutboxEvento)
class OutboxEventoAdmin(SoloLecturaAdmin):
    list_display = ('id', 'tipo', 'creado_en', 'publicado_en', 'intentos_publicacion')
    list_filter = ('tipo',)
