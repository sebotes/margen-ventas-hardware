# Margen de ventas de hardware

App en Streamlit para saber cuánto se gana realmente en cada venta de hardware. Cada factura de compra se asigna a una venta o a stock; el margen de una venta es su neto menos el costo asignado. Sumando ventas sale el margen mensual.

## Reglas de negocio

- Todo sobre **neto** (sin IVA). Sin horas propias de empleados.
- **Compra** (estado derivado): `sin_destino` → `parcial` → `stock_abierto` → `consolidada` (cuando el 100 % del neto está asignado y sin saldo de stock). Toda compra lleva proveedor y comprobante; no se repite la misma factura.
- **Stock = factura abierta**: se carga con sus ítems y cada salida descuenta de la factura más vieja con el costo de esa factura. No se puede vender más de lo que hay.
- **Venta**: `pendiente_de_compra` (hasta 15 días) → `sin_compra` (alerta) → `con_costo` → `consolidada`. Consolidar es un acto explícito de una persona y queda registrado con su email.
- Control **solo hacia adelante**: hay una fecha de corte (`FECHA_CORTE` en `servicio.py`). Antes de esa fecha solo se admiten datos marcados como prueba (`es_prueba`), que se borran con `limpiar_pruebas.py`.
- `v_alertas` marca todo lo que no cierra (compras sin destino, ventas sin compra, márgenes negativos, stock que no cuadra).

## Archivos

| Archivo | Qué hace |
|---|---|
| `schema.sql` | Tablas y vistas (`v_margen_venta`, `v_compras_estado`, `v_stock_saldo`, `v_alertas`). SQL portable entre DuckDB y Postgres. |
| `servicio.py` | Todas las reglas. Cada función valida, abre una transacción y deja registro en `auditoria`. |
| `app.py` | Pantallas: compras, ventas, asignar costo, stock, consolidar, alertas y auditoría. |
| `auth.py`, `usuarios.py` | Login propio (email y contraseña con PBKDF2-SHA256, bloqueo a los 5 fallos en 15 minutos) y administración de usuarios. |
| `db.py` | DuckDB local si no hay `DATABASE_URL`; Postgres si la hay (se lee del entorno o de un `.env` local). |
| `aplicar_schema.py`, `limpiar_pruebas.py` | Aplican el esquema en Postgres y borran los datos de prueba. |
| `tests.py` | 47 pruebas de las reglas y del login. |

## Uso local

```
pip install -r requirements.txt
python3 tests.py
streamlit run app.py          # base local dev.duckdb; DEV_USER=email para simular un usuario
```

## Despliegue

Variables (en un `.env` local, o en los *Secrets* de Streamlit Community Cloud). **Nunca se suben al repositorio:**

- `DATABASE_URL`: cadena de conexión a Postgres.
- `APP_AUTH="login"`: exige email y contraseña.

Después de aplicar el esquema (`python3 aplicar_schema.py`), los usuarios se crean con `python3 usuarios.py alta <email>`, que muestra una contraseña temporal una sola vez; cada persona la cambia al ingresar.

## Seguridad

La app no incluye datos ni claves. La protección depende del login, del bloqueo de intentos, de la auditoría y de que las claves vivan solo en variables de entorno. No hay segundo factor ni roles: quien entra puede hacer todo.
