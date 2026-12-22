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
    -- 1 si el pago del pedido se recibió (bitácora #60). Es un hecho: cancelar el pedido no lo cambia.
    pagado                 INTEGER NOT NULL CHECK (pagado IN (0, 1)),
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
    id                   INTEGER PRIMARY KEY,                  -- Ante el cliente: TCK-0001
    cliente_id           INTEGER REFERENCES clientes (id),     -- NULL: identidad no verificada (bitácora #49)
    pedido_numero        TEXT REFERENCES pedidos (numero),     -- Puede faltar: consulta sin pedido
    categoria            TEXT NOT NULL,
    estado               TEXT NOT NULL DEFAULT 'abierto' CHECK (estado IN ('abierto', 'escalado', 'resuelto')),
    descripcion          TEXT NOT NULL,
    fecha                TEXT NOT NULL,
    identidad_verificada INTEGER NOT NULL DEFAULT 1 CHECK (identidad_verificada IN (0, 1)),
    contacto_declarado   TEXT,                                 -- Solo lo que escribió el cliente
    handoff              TEXT CHECK (handoff IS NULL OR json_valid(handoff)),  -- JSON del escalado
    -- Verificado: tiene cliente. No verificado: sin cliente, sin pedido enlazado y con un contacto declarado.
    CHECK (
        (identidad_verificada = 1 AND cliente_id IS NOT NULL)
        OR (identidad_verificada = 0 AND cliente_id IS NULL AND pedido_numero IS NULL
            AND contacto_declarado IS NOT NULL)
    )
) STRICT;

-- Intentos fallidos de verificar_identidad, por email intentado (etapa 4.2, bitácora #56). Sin el email en texto ni el
-- número de pedido: solo el HMAC-SHA256 (hexadecimal) del email normalizado y cuándo falló. Cuenta exista o no el email.
CREATE TABLE intentos_verificacion (
    id         INTEGER PRIMARY KEY,
    email_hash TEXT NOT NULL CHECK (length(email_hash) = 64),
    fecha_hora TEXT NOT NULL  -- ISO (YYYY-MM-DDTHH:MM:SS), ordena bien como texto
) STRICT;

CREATE INDEX idx_pedidos_cliente ON pedidos (cliente_id);
CREATE INDEX idx_intentos_email ON intentos_verificacion (email_hash, fecha_hora);
CREATE INDEX idx_items_pedido ON items_pedido (pedido_numero);
CREATE INDEX idx_reembolsos_pedido ON reembolsos (pedido_numero);
