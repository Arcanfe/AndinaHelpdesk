-- Esquema de andina.db
--
-- Dinero: INTEGER en pesos colombianos enteros. SQLite no tiene un tipo decimal exacto y REAL es float.
-- Fechas: TEXT en formato ISO (YYYY-MM-DD), que se ordena bien como texto.
-- STRICT: SQLite respeta los tipos declarados (sin esto aceptaría texto en una columna INTEGER).

CREATE TABLE clientes (
    id       INTEGER PRIMARY KEY,
    nombre   TEXT NOT NULL,               -- No es único: dos clientes pueden llamarse igual
    email    TEXT NOT NULL UNIQUE,
    telefono TEXT
) STRICT;

CREATE TABLE productos (
    id     INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE,
    precio INTEGER NOT NULL CHECK (precio > 0),  -- Precio actual del catálogo
    es_retornable INTEGER NOT NULL DEFAULT 1 CHECK (es_retornable IN (0, 1))  -- 0: personalizado, higiene, etc.
) STRICT;

CREATE TABLE pedidos (
    numero                 TEXT PRIMARY KEY,
    cliente_id             INTEGER NOT NULL REFERENCES clientes (id),
    fecha                  TEXT NOT NULL,
    estado                 TEXT NOT NULL CHECK (
        estado IN ('pendiente', 'pagado', 'enviado', 'entregado', 'cancelado', 'devuelto')
    ),
    metodo_pago            TEXT,
    direccion_envio        TEXT,
    numero_guia            TEXT,
    fecha_entrega_estimada TEXT,
    fecha_entrega          TEXT,  -- Fecha real de entrega; distinta de la estimada
    -- Solo un pedido que llegó al cliente puede tener fecha de entrega.
    CHECK (fecha_entrega IS NULL OR estado IN ('entregado', 'devuelto'))
) STRICT;

CREATE TABLE items_pedido (
    id              INTEGER PRIMARY KEY,
    pedido_numero   TEXT NOT NULL REFERENCES pedidos (numero),
    producto_id     INTEGER NOT NULL REFERENCES productos (id),
    cantidad        INTEGER NOT NULL CHECK (cantidad > 0),
    precio_unitario INTEGER NOT NULL CHECK (precio_unitario >= 0)  -- Precio al momento de la compra
) STRICT;

CREATE TABLE reembolsos (
    id            INTEGER PRIMARY KEY,
    pedido_numero TEXT NOT NULL REFERENCES pedidos (numero),
    monto         INTEGER NOT NULL CHECK (monto > 0),
    motivo        TEXT NOT NULL,
    fecha         TEXT NOT NULL
) STRICT;

CREATE TABLE tickets (
    id            INTEGER PRIMARY KEY,
    cliente_id    INTEGER NOT NULL REFERENCES clientes (id),
    pedido_numero TEXT REFERENCES pedidos (numero),  -- Puede faltar: consulta sin pedido
    categoria     TEXT NOT NULL,
    estado        TEXT NOT NULL DEFAULT 'abierto' CHECK (estado IN ('abierto', 'escalado', 'resuelto')),
    descripcion   TEXT NOT NULL,
    fecha         TEXT NOT NULL
) STRICT;

CREATE INDEX idx_pedidos_cliente ON pedidos (cliente_id);
CREATE INDEX idx_items_pedido ON items_pedido (pedido_numero);
CREATE INDEX idx_reembolsos_pedido ON reembolsos (pedido_numero);
