-- Margen por venta de hardware. Solo hacia adelante: corte 2027-01-01.
-- SQL portable entre DuckDB (desarrollo) y Postgres (producción).
-- Reglas: todo sobre NETO (sin IVA); sin horas propias de empleados; solo ventas con hardware.

CREATE TABLE IF NOT EXISTS productos (
    id          TEXT PRIMARY KEY,
    nombre      TEXT NOT NULL UNIQUE,        -- normalizado, en minúsculas: "mouse logitech m170"
    es_prueba   BOOLEAN NOT NULL DEFAULT FALSE
);

-- Clientes: copia de los de Wispro (los carga sincronizar_clientes.py). Una venta solo se carga a un cliente de esta tabla.
CREATE TABLE IF NOT EXISTS clientes (
    id              TEXT PRIMARY KEY,        -- id público del cliente en Wispro
    wispro_id       TEXT,                    -- UUID del cliente en Wispro (las facturas lo referencian)
    nombre          TEXT NOT NULL,
    cuit            TEXT,
    email           TEXT,
    zona            TEXT,
    activo          BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE: ya no viene de Wispro (baja, otra zona, "no usar")
    sincronizado_el TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ventas (
    id             TEXT PRIMARY KEY,         -- código de trabajo: V2027-0001 (VP... si es prueba)
    fecha          DATE NOT NULL,
    cliente        TEXT NOT NULL,            -- nombre del cliente al momento de la venta
    cliente_id     TEXT REFERENCES clientes(id),
    descripcion    TEXT,
    neto           NUMERIC(14,2) NOT NULL,
    facturacion    TEXT NOT NULL DEFAULT 'abierta' CHECK (facturacion IN ('abierta', 'facturada')),
    factura_tipo   TEXT,
    factura_numero TEXT,
    consolidada_por TEXT,                    -- acto explícito de una persona (email)
    consolidada_el  TIMESTAMP,
    es_prueba      BOOLEAN NOT NULL DEFAULT FALSE,
    creado_por     TEXT NOT NULL,
    creado_el      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (factura_tipo, factura_numero)
);

-- Facturas de venta traídas de Wispro (las carga sincronizar_facturas.py; nunca a mano).
-- Se consolidan contra stock (servicio.consolidar_factura) o se descartan ("sin hardware").
CREATE TABLE IF NOT EXISTS facturas_wispro (
    id              TEXT PRIMARY KEY,        -- UUID de la factura en Wispro
    numero          TEXT NOT NULL,
    tipo            TEXT,
    emitida         DATE NOT NULL,
    cliente_id      TEXT NOT NULL REFERENCES clientes(id),
    neto            NUMERIC(14,2) NOT NULL,
    estado          TEXT,
    detalle         TEXT,                    -- descripciones de los renglones
    recurrente      BOOLEAN NOT NULL DEFAULT FALSE,  -- plan, abono u hosting: no es una venta de hardware
    descartada_por  TEXT,
    descartada_el   TIMESTAMP,
    venta_id        TEXT REFERENCES ventas(id),
    sincronizado_el TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS compras (
    id          TEXT PRIMARY KEY,
    fecha       DATE NOT NULL,
    proveedor   TEXT NOT NULL,
    cuit        TEXT,
    comprobante TEXT NOT NULL,               -- toda compra lleva factura (regla obligatoria)
    neto        NUMERIC(14,2) NOT NULL,
    iva         NUMERIC(14,2) NOT NULL DEFAULT 0,
    total       NUMERIC(14,2) NOT NULL,
    nota        TEXT,
    es_prueba   BOOLEAN NOT NULL DEFAULT FALSE,
    creado_por  TEXT NOT NULL,
    creado_el   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (proveedor, comprobante)
);

-- Respaldo de la factura (foto o PDF) de cada compra.
CREATE TABLE IF NOT EXISTS compra_archivos (
    compra_id  TEXT PRIMARY KEY REFERENCES compras(id),
    nombre     TEXT NOT NULL,
    tipo_mime  TEXT NOT NULL,
    contenido  BYTEA NOT NULL,
    creado_el  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Destino del costo de una compra: una venta o STOCK. Una compra puede repartirse en varias filas.
CREATE TABLE IF NOT EXISTS asignaciones (
    id         TEXT PRIMARY KEY,
    compra_id  TEXT NOT NULL REFERENCES compras(id),
    destino    TEXT NOT NULL CHECK (destino IN ('venta', 'stock')),
    venta_id   TEXT REFERENCES ventas(id),
    monto_neto NUMERIC(14,2) NOT NULL CHECK (monto_neto > 0),
    creado_por TEXT NOT NULL,
    creado_el  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((destino = 'venta' AND venta_id IS NOT NULL) OR (destino = 'stock' AND venta_id IS NULL))
);

-- Factura de stock abierta: una fila por ítem. El saldo baja con cada salida.
CREATE TABLE IF NOT EXISTS stock_entradas (
    id             TEXT PRIMARY KEY,
    compra_id      TEXT NOT NULL REFERENCES compras(id),
    producto_id    TEXT NOT NULL REFERENCES productos(id),
    cantidad       NUMERIC(14,3) NOT NULL CHECK (cantidad > 0),
    costo_unitario NUMERIC(14,2) NOT NULL CHECK (costo_unitario >= 0),
    creado_por     TEXT NOT NULL,
    creado_el      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Salida de stock hacia una venta, con el costo de la factura de la que sale (la más vieja primero).
CREATE TABLE IF NOT EXISTS stock_salidas (
    id             TEXT PRIMARY KEY,
    venta_id       TEXT NOT NULL REFERENCES ventas(id),
    entrada_id     TEXT NOT NULL REFERENCES stock_entradas(id),
    cantidad       NUMERIC(14,3) NOT NULL CHECK (cantidad > 0),
    costo_unitario NUMERIC(14,2) NOT NULL,
    creado_por     TEXT NOT NULL,
    creado_el      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Registro de quién hizo qué. Solo se inserta, nunca se modifica ni se borra.
CREATE TABLE IF NOT EXISTS auditoria (
    id          TEXT PRIMARY KEY,
    ts          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    usuario     TEXT NOT NULL,               -- email de quien entró a la app
    accion      TEXT NOT NULL,
    tabla       TEXT,
    registro_id TEXT,
    detalle     TEXT
);

-- Usuarios de la app (login propio). Se administran con usuarios.py.
CREATE TABLE IF NOT EXISTS usuarios (
    email         TEXT PRIMARY KEY,          -- siempre en minúsculas
    password_hash TEXT NOT NULL,             -- PBKDF2-SHA256 con sal; nunca la contraseña
    activo        BOOLEAN NOT NULL DEFAULT TRUE,
    creado_por    TEXT,
    creado_el     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Intentos de login, para bloquear tras 5 fallos en 15 minutos.
CREATE TABLE IF NOT EXISTS intentos_login (
    id    TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    ts    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ok    BOOLEAN NOT NULL
);

-- Saldo de cada ítem de factura de stock.
CREATE OR REPLACE VIEW v_stock_saldo AS
SELECT e.id AS entrada_id, e.compra_id, c.fecha AS fecha_compra, c.proveedor, c.comprobante,
       e.producto_id, p.nombre AS producto, e.cantidad, e.costo_unitario,
       e.cantidad - COALESCE(s.salido, 0) AS saldo,
       (e.cantidad - COALESCE(s.salido, 0)) * e.costo_unitario AS valor_saldo,
       c.es_prueba
FROM stock_entradas e
JOIN productos p ON p.id = e.producto_id
JOIN compras c ON c.id = e.compra_id
LEFT JOIN (SELECT entrada_id, SUM(cantidad) AS salido FROM stock_salidas GROUP BY entrada_id) s
       ON s.entrada_id = e.id;

-- Estado de cada compra (derivado): sin_destino | parcial | excedida | stock_abierto | consolidada.
CREATE OR REPLACE VIEW v_compras_estado AS
SELECT c.*,
       COALESCE(a.asignado, 0)                 AS asignado,
       c.neto - COALESCE(a.asignado, 0)        AS sin_asignar,
       COALESCE(a.a_stock, 0)                  AS asignado_stock,
       COALESCE(l.valor_entradas, 0)           AS valor_entradas,
       COALESCE(l.lotes_abiertos, 0)           AS lotes_abiertos,
       CASE WHEN COALESCE(a.asignado, 0) = 0               THEN 'sin_destino'
            WHEN c.neto - COALESCE(a.asignado, 0) > 0.005  THEN 'parcial'
            WHEN c.neto - COALESCE(a.asignado, 0) < -0.005 THEN 'excedida'
            WHEN COALESCE(l.lotes_abiertos, 0) > 0         THEN 'stock_abierto'
            ELSE 'consolidada' END             AS estado
FROM compras c
LEFT JOIN (SELECT compra_id, SUM(monto_neto) AS asignado,
                  SUM(CASE WHEN destino = 'stock' THEN monto_neto ELSE 0 END) AS a_stock
           FROM asignaciones GROUP BY compra_id) a ON a.compra_id = c.id
LEFT JOIN (SELECT compra_id, SUM(cantidad * costo_unitario) AS valor_entradas,
                  SUM(CASE WHEN saldo > 0 THEN 1 ELSE 0 END) AS lotes_abiertos
           FROM v_stock_saldo GROUP BY compra_id) l ON l.compra_id = c.id;

-- Margen por venta = neto - costo asignado (compras directas) - costo del stock consumido.
-- estado_consolidacion: pendiente_de_compra (<=15 días) | sin_compra (>15 días) | con_costo | consolidada.
CREATE OR REPLACE VIEW v_margen_venta AS
SELECT v.id, v.fecha, v.cliente, v.descripcion, v.facturacion, v.neto, v.es_prueba,
       v.consolidada_por, v.consolidada_el,
       COALESCE(d.costo, 0) AS costo_directo,
       COALESCE(s.costo, 0) AS costo_stock,
       v.neto - COALESCE(d.costo, 0) - COALESCE(s.costo, 0) AS margen,
       CASE WHEN v.neto <> 0
            THEN (v.neto - COALESCE(d.costo, 0) - COALESCE(s.costo, 0)) / v.neto END AS margen_pct,
       (COALESCE(d.costo, 0) + COALESCE(s.costo, 0)) > 0 AS tiene_costo,
       CASE WHEN v.consolidada_el IS NOT NULL                       THEN 'consolidada'
            WHEN (COALESCE(d.costo, 0) + COALESCE(s.costo, 0)) > 0  THEN 'con_costo'
            WHEN CURRENT_DATE - v.fecha <= 15                       THEN 'pendiente_de_compra'
            ELSE 'sin_compra' END AS estado_consolidacion,
       CURRENT_DATE - v.fecha AS dias
FROM ventas v
LEFT JOIN (SELECT venta_id, SUM(monto_neto) AS costo FROM asignaciones
           WHERE destino = 'venta' GROUP BY venta_id) d ON d.venta_id = v.id
LEFT JOIN (SELECT venta_id, SUM(cantidad * costo_unitario) AS costo FROM stock_salidas
           GROUP BY venta_id) s ON s.venta_id = v.id;

-- Todo lo que no cierra. Al principio salta todo; las que resulten ruido se apagan después.
CREATE OR REPLACE VIEW v_alertas AS
SELECT 'compra_sin_destino' AS alerta, id AS registro, 'compra' AS tabla, sin_asignar AS monto,
       CURRENT_DATE - fecha AS dias, proveedor || ' ' || comprobante AS detalle, es_prueba
FROM v_compras_estado WHERE estado IN ('sin_destino', 'parcial')
UNION ALL
SELECT 'asignacion_excede_compra', id, 'compra', -sin_asignar, CURRENT_DATE - fecha,
       proveedor || ' ' || comprobante, es_prueba
FROM v_compras_estado WHERE estado = 'excedida'
UNION ALL
SELECT 'stock_no_cuadra', id, 'compra', asignado_stock - valor_entradas, CURRENT_DATE - fecha,
       'asignado a stock distinto de la suma de ítems: ' || proveedor || ' ' || comprobante, es_prueba
FROM v_compras_estado WHERE ABS(asignado_stock - valor_entradas) > 0.005
UNION ALL
SELECT 'venta_sin_compra', id, 'venta', neto, dias, cliente || ': sin compra vinculada a más de 15 días', es_prueba
FROM v_margen_venta WHERE estado_consolidacion = 'sin_compra'
UNION ALL
SELECT 'venta_sin_consolidar', id, 'venta', margen, dias, cliente || ': con costo, falta consolidar', es_prueba
FROM v_margen_venta WHERE estado_consolidacion = 'con_costo'
UNION ALL
SELECT 'venta_margen_negativo', id, 'venta', margen, dias, cliente, es_prueba
FROM v_margen_venta WHERE tiene_costo AND margen < 0;
