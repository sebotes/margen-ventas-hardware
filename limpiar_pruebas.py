"""Borra TODOS los datos marcados es_prueba (hacerlo antes del 1/1/2027). La auditoría no se toca.
Uso: python3 limpiar_pruebas.py          -> muestra qué borraría
     python3 limpiar_pruebas.py --borrar -> borra"""
import sys
import db

con = db.conectar()
PASOS = [
    ("stock_salidas", "venta_id IN (SELECT id FROM ventas WHERE es_prueba) OR entrada_id IN (SELECT id FROM stock_entradas WHERE compra_id IN (SELECT id FROM compras WHERE es_prueba))"),
    ("stock_entradas", "compra_id IN (SELECT id FROM compras WHERE es_prueba)"),
    ("asignaciones", "compra_id IN (SELECT id FROM compras WHERE es_prueba) OR venta_id IN (SELECT id FROM ventas WHERE es_prueba)"),
    ("ventas", "es_prueba"),
    ("compra_archivos", "compra_id IN (SELECT id FROM compras WHERE es_prueba)"),
    ("compras", "es_prueba"),
    ("productos", "es_prueba AND id NOT IN (SELECT producto_id FROM stock_entradas)"),
]
borrar = "--borrar" in sys.argv
# Un paso por transacción, de hijos a padres: DuckDB no admite borrar padre e hijo en la misma.
# Si algo falla a mitad, la base queda consistente (solo faltan los hijos ya borrados).
for tabla, cond in PASOS:
    n = con.filas(f"SELECT COUNT(*) AS n FROM {tabla} WHERE {cond}")[0]["n"]
    print(f"{tabla}: {n}")
    if borrar and n:
        with con.transaccion():
            con.execute(f"DELETE FROM {tabla} WHERE {cond}")
print("Borrado." if borrar else "Nada borrado (agregá --borrar).")
