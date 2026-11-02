from django.urls import path

from . import views

urlpatterns = [
    path('interno/cuentas/<uuid:usuario_id>', views.estado_cuenta, name='estado-cuenta'),
]
