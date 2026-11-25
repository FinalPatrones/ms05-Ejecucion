from django.urls import path

from . import views

urlpatterns = [
    path('interno/cuentas/<uuid:usuario_id>', views.estado_cuenta, name='estado-cuenta'),
    path('interno/transferencias', views.estado_transferencias, name='estado-transferencias'),
    path('interno/cuentas/<uuid:usuario_id>/retirable', views.retirable, name='retirable'),
    path('interno/ordenes/<uuid:orden_id>/estado-externo', views.estado_externo,
         name='estado-externo'),
    path('interno/ordenes/<uuid:orden_id>/cancelar', views.cancelar_orden, name='cancelar-orden'),
    path('admin/broker/estado', views.estado_broker, name='estado-broker'),
]
