-- ============================================================================
-- SISTEMA WEB DE ADMINISTRACION DE CADENA DE FARMACIAS (MEXICO)
-- Archivo: database/schema.sql
-- Motor: MySQL 8.0+ / MariaDB 10.6+ (InnoDB, utf8mb4)
-- ============================================================================

CREATE DATABASE IF NOT EXISTS farmacia_mx
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE farmacia_mx;

-- ----------------------------------------------------------------------------
-- 1. SUCURSALES Y SEGURIDAD
-- ----------------------------------------------------------------------------

CREATE TABLE sucursales (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    clave VARCHAR(10) NOT NULL,
    nombre VARCHAR(120) NOT NULL,
    direccion VARCHAR(255) NOT NULL,
    telefono VARCHAR(20) NOT NULL,
    responsable_sanitario VARCHAR(150) NOT NULL,
    cedula_responsable VARCHAR(30) NOT NULL,
    aviso_funcionamiento VARCHAR(80) NOT NULL,
    es_matriz TINYINT(1) NOT NULL DEFAULT 0,
    activa TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT uq_sucursales_clave UNIQUE (clave)
) ENGINE=InnoDB;

CREATE TABLE roles (
    id TINYINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    clave VARCHAR(30) NOT NULL,
    nombre VARCHAR(80) NOT NULL,
    es_rol_matriz TINYINT(1) NOT NULL DEFAULT 0,
    descripcion VARCHAR(255) NULL,
    CONSTRAINT uq_roles_clave UNIQUE (clave)
) ENGINE=InnoDB;

CREATE TABLE usuarios (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NULL,
    rol_id TINYINT UNSIGNED NOT NULL,
    nombre_completo VARCHAR(150) NOT NULL,
    username VARCHAR(50) NOT NULL,
    email VARCHAR(120) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    cedula_profesional VARCHAR(30) NULL,
    acceso_todas_sucursales TINYINT(1) NOT NULL DEFAULT 0,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    ultimo_acceso DATETIME NULL,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT uq_usuarios_username UNIQUE (username),
    CONSTRAINT uq_usuarios_email UNIQUE (email),
    CONSTRAINT fk_usuarios_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_usuarios_rol FOREIGN KEY (rol_id) REFERENCES roles(id),
    INDEX idx_usuarios_sucursal_rol (sucursal_id, rol_id, activo)
) ENGINE=InnoDB;

CREATE TABLE usuario_sucursales (
    usuario_id INT UNSIGNED NOT NULL,
    sucursal_id INT UNSIGNED NOT NULL,
    PRIMARY KEY (usuario_id, sucursal_id),
    CONSTRAINT fk_us_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE,
    CONSTRAINT fk_us_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE bitacora_auditoria (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NULL,
    usuario_id INT UNSIGNED NULL,
    modulo VARCHAR(50) NOT NULL,
    accion VARCHAR(50) NOT NULL,
    entidad VARCHAR(60) NULL,
    entidad_id VARCHAR(60) NULL,
    detalle TEXT NULL,
    ip_origen VARCHAR(45) NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_bitacora_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_bitacora_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    INDEX idx_bitacora_sucursal_fecha (sucursal_id, fecha),
    INDEX idx_bitacora_usuario_fecha (usuario_id, fecha),
    INDEX idx_bitacora_modulo_accion (modulo, accion)
) ENGINE=InnoDB;

CREATE TABLE folios_consecutivos (
    sucursal_id INT UNSIGNED NOT NULL,
    tipo_documento ENUM('VENTA','CORTE','TRASPASO','ORDEN_COMPRA','RECEPCION','CONTEO') NOT NULL,
    ultimo_numero INT UNSIGNED NOT NULL DEFAULT 0,
    PRIMARY KEY (sucursal_id, tipo_documento),
    CONSTRAINT fk_folios_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 2. CATALOGO GLOBAL DE PRODUCTOS Y CONFIGURACION POR SUCURSAL
-- ----------------------------------------------------------------------------

CREATE TABLE categorias (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre VARCHAR(100) NOT NULL,
    descripcion VARCHAR(255) NULL,
    activa TINYINT(1) NOT NULL DEFAULT 1,
    CONSTRAINT uq_categorias_nombre UNIQUE (nombre)
) ENGINE=InnoDB;

CREATE TABLE laboratorios (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    nombre VARCHAR(120) NOT NULL,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    CONSTRAINT uq_laboratorios_nombre UNIQUE (nombre)
) ENGINE=InnoDB;

CREATE TABLE productos (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    codigo_barras VARCHAR(50) NOT NULL,
    nombre_comercial VARCHAR(180) NOT NULL,
    sustancia_activa VARCHAR(180) NOT NULL,
    presentacion VARCHAR(100) NOT NULL,
    concentracion VARCHAR(80) NOT NULL,
    laboratorio_id INT UNSIGNED NOT NULL,
    categoria_id INT UNSIGNED NOT NULL,
    tipo_origen ENUM('GENERICO','PATENTE','INSUMO') NOT NULL DEFAULT 'GENERICO',
    control_sanitario ENUM(
        'VENTA_LIBRE',
        'RECETA',
        'RECETA_RETENIDA',
        'CONTROLADO_G1',
        'CONTROLADO_G2',
        'CONTROLADO_G3'
    ) NOT NULL DEFAULT 'VENTA_LIBRE',
    precio_compra_base DECIMAL(10,2) NOT NULL,
    precio_venta_base DECIMAL(10,2) NOT NULL,
    tasa_iva DECIMAL(4,2) NOT NULL DEFAULT 0.00,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT uq_productos_codigo UNIQUE (codigo_barras),
    CONSTRAINT fk_productos_lab FOREIGN KEY (laboratorio_id) REFERENCES laboratorios(id),
    CONSTRAINT fk_productos_cat FOREIGN KEY (categoria_id) REFERENCES categorias(id),
    CONSTRAINT chk_productos_precios CHECK (precio_compra_base >= 0 AND precio_venta_base >= 0),
    CONSTRAINT chk_productos_iva CHECK (tasa_iva IN (0.00, 16.00)),
    INDEX idx_productos_nombre (nombre_comercial),
    INDEX idx_productos_sustancia (sustancia_activa, concentracion),
    INDEX idx_productos_control (control_sanitario, activo)
) ENGINE=InnoDB;

CREATE TABLE producto_sucursal_config (
    sucursal_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    stock_minimo INT UNSIGNED NOT NULL DEFAULT 5,
    ubicacion_anaquel VARCHAR(60) NULL,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (sucursal_id, producto_id),
    CONSTRAINT fk_psc_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_psc_producto FOREIGN KEY (producto_id) REFERENCES productos(id)
) ENGINE=InnoDB;

CREATE TABLE precios_sucursal (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    precio_venta DECIMAL(10,2) NOT NULL,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    actualizado_por_id INT UNSIGNED NULL,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT uq_precios_sucursal_prod UNIQUE (sucursal_id, producto_id),
    CONSTRAINT fk_ps_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_ps_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_ps_usuario FOREIGN KEY (actualizado_por_id) REFERENCES usuarios(id),
    CONSTRAINT chk_ps_precio CHECK (precio_venta >= 0)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 3. INVENTARIO POR LOTES, MOVIMIENTOS Y CONTEO FISICO
-- ----------------------------------------------------------------------------

CREATE TABLE lotes (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    numero_lote VARCHAR(60) NOT NULL,
    fecha_caducidad DATE NOT NULL,
    cantidad_inicial INT UNSIGNED NOT NULL,
    cantidad_actual INT UNSIGNED NOT NULL,
    costo_unitario DECIMAL(10,2) NOT NULL,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT uq_lotes_sucursal_prod_num UNIQUE (sucursal_id, producto_id, numero_lote),
    CONSTRAINT fk_lotes_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_lotes_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT chk_lotes_cantidades CHECK (cantidad_actual >= 0 AND costo_unitario >= 0),
    INDEX idx_lotes_fefo (sucursal_id, producto_id, fecha_caducidad, cantidad_actual),
    INDEX idx_lotes_caducidad (sucursal_id, fecha_caducidad, cantidad_actual)
) ENGINE=InnoDB;

CREATE TABLE movimientos_inventario (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    tipo ENUM(
        'ENTRADA_COMPRA',
        'ENTRADA_TRASPASO',
        'ENTRADA_DEVOLUCION',
        'ENTRADA_AJUSTE',
        'SALIDA_VENTA',
        'SALIDA_TRASPASO',
        'SALIDA_MERMA',
        'SALIDA_CADUCADO',
        'SALIDA_AJUSTE'
    ) NOT NULL,
    cantidad INT NOT NULL,
    stock_anterior INT NOT NULL,
    stock_nuevo INT NOT NULL,
    costo_unitario DECIMAL(10,2) NOT NULL,
    referencia_tipo VARCHAR(40) NULL,
    referencia_id BIGINT UNSIGNED NULL,
    motivo VARCHAR(255) NULL,
    usuario_id INT UNSIGNED NOT NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_mov_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_mov_lote FOREIGN KEY (lote_id) REFERENCES lotes(id),
    CONSTRAINT fk_mov_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_mov_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    CONSTRAINT chk_mov_cantidad CHECK (cantidad > 0),
    INDEX idx_mov_sucursal_fecha (sucursal_id, fecha),
    INDEX idx_mov_sucursal_prod (sucursal_id, producto_id, fecha)
) ENGINE=InnoDB;

CREATE TABLE conteos_fisicos (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    folio VARCHAR(30) NOT NULL,
    usuario_id INT UNSIGNED NOT NULL,
    estado ENUM('ABIERTO','APLICADO','CANCELADO') NOT NULL DEFAULT 'ABIERTO',
    observaciones VARCHAR(255) NULL,
    fecha_inicio DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fecha_aplicacion DATETIME NULL,
    CONSTRAINT uq_conteos_sucursal_folio UNIQUE (sucursal_id, folio),
    CONSTRAINT fk_conteos_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_conteos_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
) ENGINE=InnoDB;

CREATE TABLE conteos_fisicos_detalle (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    conteo_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    cantidad_sistema INT UNSIGNED NOT NULL,
    cantidad_fisica INT UNSIGNED NOT NULL,
    diferencia INT NOT NULL,
    motivo VARCHAR(255) NULL,
    CONSTRAINT fk_cfd_conteo FOREIGN KEY (conteo_id) REFERENCES conteos_fisicos(id) ON DELETE CASCADE,
    CONSTRAINT fk_cfd_lote FOREIGN KEY (lote_id) REFERENCES lotes(id)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 4. PROVEEDORES, COMPRAS Y CUENTAS POR PAGAR
-- ----------------------------------------------------------------------------

CREATE TABLE proveedores (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    razon_social VARCHAR(180) NOT NULL,
    nombre_comercial VARCHAR(150) NOT NULL,
    rfc VARCHAR(13) NOT NULL,
    contacto_nombre VARCHAR(120) NULL,
    telefono VARCHAR(20) NOT NULL,
    email VARCHAR(120) NULL,
    dias_credito SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    condiciones VARCHAR(255) NULL,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_proveedores_rfc UNIQUE (rfc)
) ENGINE=InnoDB;

CREATE TABLE ordenes_compra (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    folio VARCHAR(30) NOT NULL,
    sucursal_id INT UNSIGNED NOT NULL,
    proveedor_id INT UNSIGNED NOT NULL,
    es_centralizada TINYINT(1) NOT NULL DEFAULT 0,
    estado ENUM('BORRADOR','ENVIADA','PARCIAL','RECIBIDA','CANCELADA') NOT NULL DEFAULT 'BORRADOR',
    subtotal DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    iva DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    observaciones VARCHAR(255) NULL,
    creado_por_id INT UNSIGNED NOT NULL,
    fecha_emision DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fecha_esperada DATE NULL,
    CONSTRAINT uq_oc_folio UNIQUE (folio),
    CONSTRAINT fk_oc_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_oc_proveedor FOREIGN KEY (proveedor_id) REFERENCES proveedores(id),
    CONSTRAINT fk_oc_usuario FOREIGN KEY (creado_por_id) REFERENCES usuarios(id),
    INDEX idx_oc_sucursal_estado (sucursal_id, estado, fecha_emision)
) ENGINE=InnoDB;

CREATE TABLE ordenes_compra_detalle (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    orden_compra_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    sucursal_destino_id INT UNSIGNED NOT NULL,
    cantidad_pedida INT UNSIGNED NOT NULL,
    cantidad_recibida INT UNSIGNED NOT NULL DEFAULT 0,
    costo_unitario DECIMAL(10,2) NOT NULL,
    tasa_iva DECIMAL(4,2) NOT NULL DEFAULT 0.00,
    CONSTRAINT fk_ocd_orden FOREIGN KEY (orden_compra_id) REFERENCES ordenes_compra(id) ON DELETE CASCADE,
    CONSTRAINT fk_ocd_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_ocd_sucursal_dest FOREIGN KEY (sucursal_destino_id) REFERENCES sucursales(id),
    CONSTRAINT chk_ocd_cant CHECK (cantidad_pedida > 0 AND costo_unitario >= 0)
) ENGINE=InnoDB;

CREATE TABLE recepciones_compra (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    folio VARCHAR(30) NOT NULL,
    orden_compra_id INT UNSIGNED NOT NULL,
    sucursal_id INT UNSIGNED NOT NULL,
    numero_factura VARCHAR(60) NULL,
    recibido_por_id INT UNSIGNED NOT NULL,
    fecha_recepcion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    observaciones VARCHAR(255) NULL,
    CONSTRAINT uq_recepcion_folio UNIQUE (folio),
    CONSTRAINT fk_rec_oc FOREIGN KEY (orden_compra_id) REFERENCES ordenes_compra(id),
    CONSTRAINT fk_rec_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_rec_usuario FOREIGN KEY (recibido_por_id) REFERENCES usuarios(id),
    INDEX idx_rec_sucursal_fecha (sucursal_id, fecha_recepcion)
) ENGINE=InnoDB;

CREATE TABLE recepciones_compra_detalle (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    recepcion_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    cantidad INT UNSIGNED NOT NULL,
    costo_unitario DECIMAL(10,2) NOT NULL,
    CONSTRAINT fk_rcd_recepcion FOREIGN KEY (recepcion_id) REFERENCES recepciones_compra(id) ON DELETE CASCADE,
    CONSTRAINT fk_rcd_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_rcd_lote FOREIGN KEY (lote_id) REFERENCES lotes(id)
) ENGINE=InnoDB;

CREATE TABLE cuentas_por_pagar (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    proveedor_id INT UNSIGNED NOT NULL,
    recepcion_id INT UNSIGNED NOT NULL,
    numero_factura VARCHAR(60) NULL,
    monto_total DECIMAL(12,2) NOT NULL,
    saldo_pendiente DECIMAL(12,2) NOT NULL,
    fecha_emision DATE NOT NULL,
    fecha_vencimiento DATE NOT NULL,
    estado ENUM('PENDIENTE','PARCIAL','PAGADA','CANCELADA') NOT NULL DEFAULT 'PENDIENTE',
    CONSTRAINT fk_cxp_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_cxp_proveedor FOREIGN KEY (proveedor_id) REFERENCES proveedores(id),
    CONSTRAINT fk_cxp_recepcion FOREIGN KEY (recepcion_id) REFERENCES recepciones_compra(id),
    CONSTRAINT chk_cxp_montos CHECK (monto_total >= 0 AND saldo_pendiente >= 0),
    INDEX idx_cxp_sucursal_estado (sucursal_id, estado, fecha_vencimiento)
) ENGINE=InnoDB;

CREATE TABLE pagos_proveedores (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    cuenta_por_pagar_id INT UNSIGNED NOT NULL,
    sucursal_id INT UNSIGNED NOT NULL,
    monto DECIMAL(12,2) NOT NULL,
    forma_pago ENUM('EFECTIVO','TRANSFERENCIA','CHEQUE','TARJETA') NOT NULL,
    referencia VARCHAR(80) NULL,
    usuario_id INT UNSIGNED NOT NULL,
    fecha_pago DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_pp_cxp FOREIGN KEY (cuenta_por_pagar_id) REFERENCES cuentas_por_pagar(id),
    CONSTRAINT fk_pp_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_pp_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    CONSTRAINT chk_pp_monto CHECK (monto > 0)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 5. CLIENTES (GLOBALES CON CREDITO DE CADENA), CAJAS Y VENTAS
-- ----------------------------------------------------------------------------

CREATE TABLE clientes (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_registro_id INT UNSIGNED NOT NULL,
    nombre_completo VARCHAR(160) NOT NULL,
    telefono VARCHAR(20) NOT NULL,
    email VARCHAR(120) NULL,
    direccion VARCHAR(255) NULL,
    rfc VARCHAR(13) NULL,
    credito_activo TINYINT(1) NOT NULL DEFAULT 0,
    limite_credito DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    saldo_actual DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    dias_credito SMALLINT UNSIGNED NOT NULL DEFAULT 15,
    activo TINYINT(1) NOT NULL DEFAULT 1,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_clientes_telefono UNIQUE (telefono),
    CONSTRAINT fk_clientes_sucursal FOREIGN KEY (sucursal_registro_id) REFERENCES sucursales(id),
    CONSTRAINT chk_clientes_credito CHECK (limite_credito >= 0 AND saldo_actual >= 0),
    INDEX idx_clientes_nombre (nombre_completo)
) ENGINE=InnoDB;

CREATE TABLE cajas (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    nombre VARCHAR(60) NOT NULL,
    activa TINYINT(1) NOT NULL DEFAULT 1,
    CONSTRAINT uq_cajas_sucursal_nombre UNIQUE (sucursal_id, nombre),
    CONSTRAINT fk_cajas_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id)
) ENGINE=InnoDB;

CREATE TABLE turnos_caja (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    caja_id INT UNSIGNED NOT NULL,
    folio VARCHAR(30) NOT NULL,
    usuario_id INT UNSIGNED NOT NULL,
    fecha_apertura DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fecha_cierre DATETIME NULL,
    fondo_inicial DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total_efectivo_esperado DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total_tarjeta_esperado DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total_transferencia_esperado DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total_credito_esperado DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total_retiros DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    efectivo_contado DECIMAL(12,2) NULL,
    diferencia DECIMAL(12,2) NULL,
    estado ENUM('ABIERTO','CERRADO') NOT NULL DEFAULT 'ABIERTO',
    observaciones VARCHAR(255) NULL,
    CONSTRAINT uq_turnos_sucursal_folio UNIQUE (sucursal_id, folio),
    CONSTRAINT fk_turnos_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_turnos_caja FOREIGN KEY (caja_id) REFERENCES cajas(id),
    CONSTRAINT fk_turnos_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    INDEX idx_turnos_sucursal_estado (sucursal_id, estado, fecha_apertura)
) ENGINE=InnoDB;

CREATE TABLE retiros_caja (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    turno_caja_id INT UNSIGNED NOT NULL,
    monto DECIMAL(12,2) NOT NULL,
    motivo VARCHAR(200) NOT NULL,
    usuario_id INT UNSIGNED NOT NULL,
    autorizado_por_id INT UNSIGNED NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_retiros_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_retiros_turno FOREIGN KEY (turno_caja_id) REFERENCES turnos_caja(id),
    CONSTRAINT fk_retiros_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    CONSTRAINT fk_retiros_autoriza FOREIGN KEY (autorizado_por_id) REFERENCES usuarios(id),
    CONSTRAINT chk_retiros_monto CHECK (monto > 0)
) ENGINE=InnoDB;

CREATE TABLE ventas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    turno_caja_id INT UNSIGNED NOT NULL,
    folio VARCHAR(30) NOT NULL,
    cliente_id INT UNSIGNED NULL,
    usuario_id INT UNSIGNED NOT NULL,
    subtotal DECIMAL(12,2) NOT NULL,
    descuento_total DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    iva_total DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    total DECIMAL(12,2) NOT NULL,
    forma_pago ENUM('EFECTIVO','TARJETA','TRANSFERENCIA','CREDITO') NOT NULL,
    monto_recibido DECIMAL(12,2) NULL,
    cambio DECIMAL(12,2) NULL,
    fecha_vencimiento_credito DATE NULL,
    estado ENUM('COMPLETADA','CANCELADA','DEVOLUCION_PARCIAL') NOT NULL DEFAULT 'COMPLETADA',
    motivo_cancelacion VARCHAR(255) NULL,
    autorizado_por_id INT UNSIGNED NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ventas_sucursal_folio UNIQUE (sucursal_id, folio),
    CONSTRAINT fk_ventas_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_ventas_turno FOREIGN KEY (turno_caja_id) REFERENCES turnos_caja(id),
    CONSTRAINT fk_ventas_cliente FOREIGN KEY (cliente_id) REFERENCES clientes(id),
    CONSTRAINT fk_ventas_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    CONSTRAINT fk_ventas_autoriza FOREIGN KEY (autorizado_por_id) REFERENCES usuarios(id),
    CONSTRAINT chk_ventas_totales CHECK (subtotal >= 0 AND descuento_total >= 0 AND iva_total >= 0 AND total >= 0),
    INDEX idx_ventas_sucursal_fecha (sucursal_id, fecha),
    INDEX idx_ventas_sucursal_estado (sucursal_id, estado, fecha),
    INDEX idx_ventas_cliente (cliente_id, fecha)
) ENGINE=InnoDB;

CREATE TABLE ventas_detalle (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    venta_id BIGINT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    cantidad INT UNSIGNED NOT NULL,
    cantidad_devuelta INT UNSIGNED NOT NULL DEFAULT 0,
    precio_unitario DECIMAL(10,2) NOT NULL,
    descuento_linea DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    tasa_iva DECIMAL(4,2) NOT NULL DEFAULT 0.00,
    iva_linea DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    subtotal_linea DECIMAL(12,2) NOT NULL,
    costo_unitario DECIMAL(10,2) NOT NULL,
    CONSTRAINT fk_vd_venta FOREIGN KEY (venta_id) REFERENCES ventas(id) ON DELETE CASCADE,
    CONSTRAINT fk_vd_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_vd_lote FOREIGN KEY (lote_id) REFERENCES lotes(id),
    CONSTRAINT chk_vd_cant CHECK (cantidad > 0 AND cantidad_devuelta <= cantidad),
    INDEX idx_vd_producto (producto_id)
) ENGINE=InnoDB;

CREATE TABLE abonos_credito (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    cliente_id INT UNSIGNED NOT NULL,
    sucursal_id INT UNSIGNED NOT NULL,
    venta_id BIGINT UNSIGNED NULL,
    turno_caja_id INT UNSIGNED NULL,
    monto DECIMAL(12,2) NOT NULL,
    forma_pago ENUM('EFECTIVO','TARJETA','TRANSFERENCIA') NOT NULL,
    observaciones VARCHAR(255) NULL,
    usuario_id INT UNSIGNED NOT NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_abonos_cliente FOREIGN KEY (cliente_id) REFERENCES clientes(id),
    CONSTRAINT fk_abonos_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_abonos_venta FOREIGN KEY (venta_id) REFERENCES ventas(id),
    CONSTRAINT fk_abonos_turno FOREIGN KEY (turno_caja_id) REFERENCES turnos_caja(id),
    CONSTRAINT fk_abonos_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    CONSTRAINT chk_abonos_monto CHECK (monto > 0),
    INDEX idx_abonos_cliente_fecha (cliente_id, fecha),
    INDEX idx_abonos_sucursal_fecha (sucursal_id, fecha)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 6. RECETAS, TRASPASOS Y LIBRO DE MEDICAMENTOS CONTROLADOS
-- ----------------------------------------------------------------------------

CREATE TABLE recetas (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    venta_id BIGINT UNSIGNED NOT NULL,
    folio_receta VARCHAR(60) NOT NULL,
    nombre_medico VARCHAR(150) NOT NULL,
    cedula_profesional VARCHAR(30) NOT NULL,
    institucion VARCHAR(150) NOT NULL,
    fecha_emision DATE NOT NULL,
    nombre_paciente VARCHAR(150) NOT NULL,
    es_retenida TINYINT(1) NOT NULL DEFAULT 0,
    estado ENUM('SURTIDA','RETENIDA','CANCELADA') NOT NULL DEFAULT 'SURTIDA',
    usuario_id INT UNSIGNED NOT NULL,
    creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_recetas_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_recetas_venta FOREIGN KEY (venta_id) REFERENCES ventas(id),
    CONSTRAINT fk_recetas_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
    INDEX idx_recetas_sucursal_fecha (sucursal_id, fecha_emision),
    INDEX idx_recetas_cedula (cedula_profesional)
) ENGINE=InnoDB;

CREATE TABLE recetas_detalle (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    receta_id BIGINT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    cantidad_surtida INT UNSIGNED NOT NULL,
    CONSTRAINT fk_rd_receta FOREIGN KEY (receta_id) REFERENCES recetas(id) ON DELETE CASCADE,
    CONSTRAINT fk_rd_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_rd_lote FOREIGN KEY (lote_id) REFERENCES lotes(id)
) ENGINE=InnoDB;

CREATE TABLE traspasos (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    folio VARCHAR(30) NOT NULL,
    sucursal_origen_id INT UNSIGNED NOT NULL,
    sucursal_destino_id INT UNSIGNED NOT NULL,
    estado ENUM('SOLICITADO','APROBADO','EN_TRANSITO','RECIBIDO','CON_DIFERENCIA','CANCELADO') NOT NULL DEFAULT 'SOLICITADO',
    es_solicitud TINYINT(1) NOT NULL DEFAULT 0,
    contiene_controlados TINYINT(1) NOT NULL DEFAULT 0,
    creado_por_id INT UNSIGNED NOT NULL,
    aprobado_por_id INT UNSIGNED NULL,
    enviado_por_id INT UNSIGNED NULL,
    recibido_por_id INT UNSIGNED NULL,
    autorizacion_farm_origen_id INT UNSIGNED NULL,
    autorizacion_farm_destino_id INT UNSIGNED NULL,
    observaciones VARCHAR(255) NULL,
    fecha_solicitud DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    fecha_envio DATETIME NULL,
    fecha_recepcion DATETIME NULL,
    CONSTRAINT uq_traspasos_folio UNIQUE (folio),
    CONSTRAINT fk_trasp_origen FOREIGN KEY (sucursal_origen_id) REFERENCES sucursales(id),
    CONSTRAINT fk_trasp_destino FOREIGN KEY (sucursal_destino_id) REFERENCES sucursales(id),
    CONSTRAINT fk_trasp_crea FOREIGN KEY (creado_por_id) REFERENCES usuarios(id),
    CONSTRAINT fk_trasp_aprueba FOREIGN KEY (aprobado_por_id) REFERENCES usuarios(id),
    CONSTRAINT fk_trasp_envia FOREIGN KEY (enviado_por_id) REFERENCES usuarios(id),
    CONSTRAINT fk_trasp_recibe FOREIGN KEY (recibido_por_id) REFERENCES usuarios(id),
    CONSTRAINT fk_trasp_farm_orig FOREIGN KEY (autorizacion_farm_origen_id) REFERENCES usuarios(id),
    CONSTRAINT fk_trasp_farm_dest FOREIGN KEY (autorizacion_farm_destino_id) REFERENCES usuarios(id),
    CONSTRAINT chk_trasp_sucursales CHECK (sucursal_origen_id <> sucursal_destino_id),
    INDEX idx_trasp_origen_estado (sucursal_origen_id, estado),
    INDEX idx_trasp_destino_estado (sucursal_destino_id, estado)
) ENGINE=InnoDB;

CREATE TABLE traspasos_detalle (
    id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    traspaso_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    lote_origen_id INT UNSIGNED NULL,
    lote_destino_id INT UNSIGNED NULL,
    cantidad_solicitada INT UNSIGNED NOT NULL,
    cantidad_enviada INT UNSIGNED NOT NULL DEFAULT 0,
    cantidad_recibida INT UNSIGNED NOT NULL DEFAULT 0,
    costo_unitario DECIMAL(10,2) NULL,
    fecha_caducidad DATE NULL,
    motivo_diferencia VARCHAR(255) NULL,
    CONSTRAINT fk_td_traspaso FOREIGN KEY (traspaso_id) REFERENCES traspasos(id) ON DELETE CASCADE,
    CONSTRAINT fk_td_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_td_lote_orig FOREIGN KEY (lote_origen_id) REFERENCES lotes(id),
    CONSTRAINT fk_td_lote_dest FOREIGN KEY (lote_destino_id) REFERENCES lotes(id),
    CONSTRAINT chk_td_cant CHECK (cantidad_solicitada > 0)
) ENGINE=InnoDB;

CREATE TABLE libro_controlados (
    id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    sucursal_id INT UNSIGNED NOT NULL,
    producto_id INT UNSIGNED NOT NULL,
    lote_id INT UNSIGNED NOT NULL,
    tipo_movimiento ENUM('ENTRADA_COMPRA','ENTRADA_TRASPASO','SALIDA_VENTA','SALIDA_TRASPASO','BAJA_CADUCIDAD','AJUSTE') NOT NULL,
    cantidad INT UNSIGNED NOT NULL,
    saldo_anterior INT UNSIGNED NOT NULL,
    saldo_resultante INT UNSIGNED NOT NULL,
    receta_id BIGINT UNSIGNED NULL,
    traspaso_id INT UNSIGNED NULL,
    responsable_sanitario_id INT UNSIGNED NOT NULL,
    observaciones VARCHAR(255) NULL,
    fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_lc_sucursal FOREIGN KEY (sucursal_id) REFERENCES sucursales(id),
    CONSTRAINT fk_lc_producto FOREIGN KEY (producto_id) REFERENCES productos(id),
    CONSTRAINT fk_lc_lote FOREIGN KEY (lote_id) REFERENCES lotes(id),
    CONSTRAINT fk_lc_receta FOREIGN KEY (receta_id) REFERENCES recetas(id),
    CONSTRAINT fk_lc_traspaso FOREIGN KEY (traspaso_id) REFERENCES traspasos(id),
    CONSTRAINT fk_lc_responsable FOREIGN KEY (responsable_sanitario_id) REFERENCES usuarios(id),
    INDEX idx_lc_sucursal_prod_fecha (sucursal_id, producto_id, fecha)
) ENGINE=InnoDB;

-- ----------------------------------------------------------------------------
-- 7. VISTAS UTILES (MULTI-SUCURSAL)
-- ----------------------------------------------------------------------------

CREATE OR REPLACE VIEW v_existencias_por_sucursal AS
SELECT
    s.id AS sucursal_id,
    s.clave AS sucursal_clave,
    s.nombre AS sucursal_nombre,
    p.id AS producto_id,
    p.codigo_barras,
    p.nombre_comercial,
    p.sustancia_activa,
    p.concentracion,
    p.presentacion,
    p.control_sanitario,
    COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente,
    p.tasa_iva,
    COALESCE(psc.stock_minimo, 5) AS stock_minimo,
    psc.ubicacion_anaquel,
    COALESCE(SUM(CASE WHEN l.fecha_caducidad >= CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_disponible,
    COALESCE(SUM(CASE WHEN l.fecha_caducidad < CURDATE() AND l.activo = 1 THEN l.cantidad_actual ELSE 0 END), 0) AS stock_caducado
FROM sucursales s
CROSS JOIN productos p
LEFT JOIN producto_sucursal_config psc
    ON psc.sucursal_id = s.id AND psc.producto_id = p.id
LEFT JOIN precios_sucursal ps
    ON ps.sucursal_id = s.id AND ps.producto_id = p.id AND ps.activo = 1
LEFT JOIN lotes l
    ON l.sucursal_id = s.id AND l.producto_id = p.id
WHERE s.activa = 1 AND p.activo = 1
GROUP BY
    s.id, s.clave, s.nombre, p.id, p.codigo_barras, p.nombre_comercial,
    p.sustancia_activa, p.concentracion, p.presentacion, p.control_sanitario,
    ps.precio_venta, p.precio_venta_base, p.tasa_iva, psc.stock_minimo, psc.ubicacion_anaquel;

CREATE OR REPLACE VIEW v_alertas_caducidad AS
SELECT
    l.id AS lote_id,
    l.sucursal_id,
    s.clave AS sucursal_clave,
    s.nombre AS sucursal_nombre,
    p.id AS producto_id,
    p.codigo_barras,
    p.nombre_comercial,
    l.numero_lote,
    l.fecha_caducidad,
    l.cantidad_actual,
    DATEDIFF(l.fecha_caducidad, CURDATE()) AS dias_restantes,
    CASE
        WHEN l.fecha_caducidad < CURDATE() THEN 'CADUCADO'
        WHEN DATEDIFF(l.fecha_caducidad, CURDATE()) <= 30 THEN '30_DIAS'
        WHEN DATEDIFF(l.fecha_caducidad, CURDATE()) <= 60 THEN '60_DIAS'
        WHEN DATEDIFF(l.fecha_caducidad, CURDATE()) <= 90 THEN '90_DIAS'
        ELSE 'VIGENTE'
    END AS nivel_alerta
FROM lotes l
INNER JOIN sucursales s ON s.id = l.sucursal_id
INNER JOIN productos p ON p.id = l.producto_id
WHERE l.activo = 1
  AND l.cantidad_actual > 0
  AND DATEDIFF(l.fecha_caducidad, CURDATE()) <= 90;

CREATE OR REPLACE VIEW v_alertas_stock_bajo AS
SELECT *
FROM v_existencias_por_sucursal
WHERE stock_disponible <= stock_minimo;

CREATE OR REPLACE VIEW v_resumen_credito_clientes AS
SELECT
    c.id AS cliente_id,
    c.nombre_completo,
    c.telefono,
    c.limite_credito,
    c.saldo_actual,
    (c.limite_credito - c.saldo_actual) AS credito_disponible,
    c.dias_credito,
    COUNT(v.id) AS total_ventas_credito
FROM clientes c
LEFT JOIN ventas v
    ON v.cliente_id = c.id AND v.forma_pago = 'CREDITO' AND v.estado = 'COMPLETADA'
WHERE c.credito_activo = 1 AND c.activo = 1
GROUP BY c.id, c.nombre_completo, c.telefono, c.limite_credito, c.saldo_actual, c.dias_credito;
