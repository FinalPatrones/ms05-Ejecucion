# 2026-11-15 · comisionistaId en la ejecución

**Qué:** `OrdenExterna.comisionista_id` (migración 0010) se toma de `OrdenLista` y se emite en todos los eventos de ejecución (`_datos_comunes`): `OrdenEjecutada`, `OrdenRechazada`, etc.

**Por qué:** ms06 reparte la comisión 60/40 y acredita el fondo de Acciones UD según si la orden tiene comisionista; ms12 sigue las órdenes firmadas. Sin el campo en los eventos de ms05, la liquidación no sabría que la orden la firmó un comisionista.

**Cómo se verificó:** prueba en `test_ordenes.py` (orden con y sin comisionista). `make calidad`: Ruff, Pylint y cobertura 82 %.
