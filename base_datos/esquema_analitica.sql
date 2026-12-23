-- Esquema de analitica.db (etapa 5.0, bitácora #69)
--
-- Base aparte de andina.db, solo para los agentes de investigación de la Fase 5. La genera
-- scripts/generar_analitica.py con datos inventados y causas plantadas; no la usa el agente de clientes.
--
-- Dinero: INTEGER en pesos colombianos enteros. Fechas: TEXT en formato ISO (YYYY-MM-DD).
-- STRICT: SQLite respeta los tipos declarados.

CREATE TABLE proveedores (
    id     INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE
) STRICT;

CREATE TABLE productos (
    id           INTEGER PRIMARY KEY,
    nombre       TEXT NOT NULL UNIQUE,
    categoria    TEXT NOT NULL CHECK (categoria IN ('audifonos', 'parlantes', 'computo', 'accesorios', 'hogar')),
    proveedor_id INTEGER NOT NULL REFERENCES proveedores (id),
    precio       INTEGER NOT NULL CHECK (precio > 0)
) STRICT;

CREATE TABLE pedidos (
    numero                 TEXT PRIMARY KEY,  -- H-2607-0001: año y mes del pedido + consecutivo del mes
    fecha                  TEXT NOT NULL,
    region                 TEXT NOT NULL,
    transportadora         TEXT NOT NULL,
    fecha_entrega_estimada TEXT NOT NULL,
    fecha_entrega          TEXT NOT NULL,     -- Fecha real; si es posterior a la estimada, llegó tarde
    CHECK (fecha_entrega_estimada > fecha AND fecha_entrega > fecha)
) STRICT;

CREATE TABLE items_pedido (
    id              INTEGER PRIMARY KEY,
    pedido_numero   TEXT NOT NULL REFERENCES pedidos (numero),
    producto_id     INTEGER NOT NULL REFERENCES productos (id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),
    precio_unitario INTEGER NOT NULL CHECK (precio_unitario > 0)
) STRICT;

-- Una devolución es de una línea del pedido (pedido + producto).
CREATE TABLE devoluciones (
    id            INTEGER PRIMARY KEY,
    pedido_numero TEXT NOT NULL REFERENCES pedidos (numero),
    producto_id   INTEGER NOT NULL REFERENCES productos (id),
    fecha         TEXT NOT NULL,
    motivo        TEXT NOT NULL CHECK (
        motivo IN ('defectuoso', 'llego_danado', 'no_es_lo_pedido', 'llego_tarde', 'ya_no_lo_quiere', 'otro')
    ),
    UNIQUE (pedido_numero, producto_id)
) STRICT;

CREATE TABLE tickets (
    id            INTEGER PRIMARY KEY,
    pedido_numero TEXT REFERENCES pedidos (numero),  -- Puede faltar: consulta sin pedido
    -- El producto del que trata (#75): el de la devolución. NULL si el ticket es del pedido entero (un aviso de
    -- retraso, un pago) o no tiene pedido. Un producto exige un pedido.
    producto_id   INTEGER REFERENCES productos (id) CHECK (producto_id IS NULL OR pedido_numero IS NOT NULL),
    fecha         TEXT NOT NULL,
    categoria     TEXT NOT NULL CHECK (
        categoria IN ('producto_defectuoso', 'envio_retrasado', 'devolucion', 'pago', 'facturacion', 'consulta_general')
    ),
    texto         TEXT NOT NULL
) STRICT;

-- Informes de calidad que envían los proveedores (una fuente más, que puede contradecir a las otras: 5.4).
CREATE TABLE informes_calidad (
    id           INTEGER PRIMARY KEY,
    proveedor_id INTEGER NOT NULL REFERENCES proveedores (id),
    producto_id  INTEGER NOT NULL REFERENCES productos (id),
    fecha        TEXT NOT NULL,
    lote         TEXT NOT NULL,
    resultado    TEXT NOT NULL CHECK (resultado IN ('aprobado', 'rechazado')),
    texto        TEXT NOT NULL
) STRICT;

-- Cobertura de los datos (bitácora #71): periodo de los pedidos y fecha de corte, para que quien investiga sepa hasta
-- cuándo se registraron devoluciones y tickets (censura). La escribe el generador; las herramientas la citan.
CREATE TABLE metadatos (
    clave TEXT PRIMARY KEY CHECK (clave IN ('pedidos_desde', 'pedidos_hasta', 'corte')),
    valor TEXT NOT NULL
) STRICT;
