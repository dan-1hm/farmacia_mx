-- ============================================================================
-- DATOS DE PRUEBA REALISTAS (3 SUCURSALES, 50 PRODUCTOS, LOTES, VENTAS)
-- Archivo: database/seed.sql
-- ============================================================================

USE farmacia_mx;

-- 1. SUCURSALES
INSERT INTO sucursales (clave, nombre, direccion, telefono, responsable_sanitario, cedula_responsable, aviso_funcionamiento, es_matriz) VALUES
('SUC01', 'Farmacia Salud MX - Matriz Centro', 'Av. Independencia 145, Col. Centro, Toluca, Edo. Mex.', '722-214-8801', 'Q.F.B. Laura Mendoza Ríos', '8451290', 'AF-15-2024-00142', 1),
('SUC02', 'Farmacia Salud MX - Norte', 'Blvd. Isidro Fabela 610, Col. Doctores, Toluca, Edo. Mex.', '722-219-4402', 'Q.F.B. Roberto Sánchez Cruz', '9123405', 'AF-15-2024-00289', 0),
('SUC03', 'Farmacia Salud MX - Sur', 'Calz. al Pacífico 320, Metepec, Edo. Mex.', '722-232-7703', 'Q.F.B. Ana Karen López Vega', '9784512', 'AF-15-2025-00054', 0);

-- 2. FOLIOS INICIALES POR SUCURSAL
INSERT INTO folios_consecutivos (sucursal_id, tipo_documento, ultimo_numero)
SELECT s.id, t.tipo, 0
FROM sucursales s
CROSS JOIN (
    SELECT 'VENTA' AS tipo UNION ALL
    SELECT 'CORTE' UNION ALL
    SELECT 'TRASPASO' UNION ALL
    SELECT 'ORDEN_COMPRA' UNION ALL
    SELECT 'RECEPCION' UNION ALL
    SELECT 'CONTEO'
) t;

-- 3. ROLES
INSERT INTO roles (clave, nombre, es_rol_matriz, descripcion) VALUES
('DUENO', 'Dueño / Dirección', 1, 'Acceso total a todas las sucursales, reportes directivos y auditoría'),
('ADMIN_GENERAL', 'Administrador General', 1, 'Administra catálogo global, sucursales, usuarios, compras y reportes'),
('GERENTE', 'Gerente de Sucursal', 0, 'Administra operación, cortes, cancelaciones y reportes de su sucursal'),
('FARMACEUTICO', 'Farmacéutico Responsable', 0, 'Autoriza venta de controlados, recetas retenidas y traspasos controlados'),
('CAJERO', 'Cajero', 0, 'Opera punto de venta, cobros y apertura/corte de su turno'),
('ALMACEN', 'Almacén', 0, 'Recepción de compras, conteos físicos, lotes y traspasos');

-- 4. USUARIOS (Contrasena base de pruebas: Farmacia2026! - se regenera en Fase 2)
-- Hash pbkdf2:sha256 de ejemplo para pruebas iniciales
SET @pwd = 'scrypt:32768:8:1$seedplaceholder$00000000000000000000000000000000';

INSERT INTO usuarios (sucursal_id, rol_id, nombre_completo, username, email, password_hash, cedula_profesional, acceso_todas_sucursales) VALUES
(1, 1, 'Carlos Ramírez Ortega', 'dueno', 'dueno@saludmx.com', @pwd, NULL, 1),
(1, 2, 'Patricia Morales Díaz', 'admin', 'admin@saludmx.com', @pwd, NULL, 1),
-- Sucursal 1 (Centro)
(1, 3, 'Jorge Luis Herrera', 'gerente1', 'gerente1@saludmx.com', @pwd, NULL, 0),
(1, 4, 'Q.F.B. Laura Mendoza Ríos', 'farma1', 'farma1@saludmx.com', @pwd, '8451290', 0),
(1, 5, 'Sofía Martínez Luna', 'cajero1', 'cajero1@saludmx.com', @pwd, NULL, 0),
(1, 6, 'Miguel Ángel Torres', 'almacen1', 'almacen1@saludmx.com', @pwd, NULL, 0),
-- Sucursal 2 (Norte)
(2, 3, 'Elena Castro Navarro', 'gerente2', 'gerente2@saludmx.com', @pwd, NULL, 0),
(2, 4, 'Q.F.B. Roberto Sánchez Cruz', 'farma2', 'farma2@saludmx.com', @pwd, '9123405', 0),
(2, 5, 'Diego Flores Aguilar', 'cajero2', 'cajero2@saludmx.com', @pwd, NULL, 0),
(2, 6, 'Luis Fernando Reyes', 'almacen2', 'almacen2@saludmx.com', @pwd, NULL, 0),
-- Sucursal 3 (Sur)
(3, 3, 'Valeria Guzmán Pardo', 'gerente3', 'gerente3@saludmx.com', @pwd, NULL, 0),
(3, 4, 'Q.F.B. Ana Karen López Vega', 'farma3', 'farma3@saludmx.com', @pwd, '9784512', 0),
(3, 5, 'Andrés Vargas Solís', 'cajero3', 'cajero3@saludmx.com', @pwd, NULL, 0),
(3, 6, 'Héctor Romero Silva', 'almacen3', 'almacen3@saludmx.com', @pwd, NULL, 0);

-- 5. CATEGORIAS Y LABORATORIOS
INSERT INTO categorias (nombre) VALUES
('Analgésicos y Antiinflamatorios'),
('Antibióticos'),
('Antigripales y Respiratorios'),
('Gastrointestinales'),
('Cardiometabólicos'),
('Sistema Nervioso / Controlados'),
('Vitaminas y Suplementos'),
('Material de Curación'),
('Higiene y Cuidado Personal'),
('Dermatológicos y Oftálmicos');

INSERT INTO laboratorios (nombre) VALUES
('Laboratorios Pisa'),
('Liomont'),
('Bayer'),
('Sanofi'),
('Chinoin'),
('Silanes'),
('Maver'),
('AMS (Antibióticos de México)'),
('Genomma Lab'),
('Pfizer'),
('Roche'),
('3M / Nexcare');

-- 6. 50 PRODUCTOS REALISTAS (MEXICO)
INSERT INTO productos (
    codigo_barras, nombre_comercial, sustancia_activa, presentacion, concentracion,
    laboratorio_id, categoria_id, tipo_origen, control_sanitario,
    precio_compra_base, precio_venta_base, tasa_iva
) VALUES
-- Analgesicos (con pares patente/generico para probar sustitutos)
('7501001000011', 'Tempra 500 mg', 'Paracetamol', 'Caja c/20 tabletas', '500 mg', 2, 1, 'PATENTE', 'VENTA_LIBRE', 48.00, 79.00, 0.00),
('7501001000028', 'Paracetamol GI 500 mg', 'Paracetamol', 'Caja c/20 tabletas', '500 mg', 1, 1, 'GENERICO', 'VENTA_LIBRE', 14.00, 29.00, 0.00),
('7501001000035', 'Advil 400 mg', 'Ibuprofeno', 'Caja c/10 cápsulas', '400 mg', 10, 1, 'PATENTE', 'VENTA_LIBRE', 62.00, 98.00, 0.00),
('7501001000042', 'Ibuprofeno GI 400 mg', 'Ibuprofeno', 'Caja c/10 tabletas', '400 mg', 7, 1, 'GENERICO', 'VENTA_LIBRE', 16.00, 34.00, 0.00),
('7501001000059', 'Flanax 550 mg', 'Naproxeno sódico', 'Caja c/12 tabletas', '550 mg', 3, 1, 'PATENTE', 'VENTA_LIBRE', 95.00, 148.00, 0.00),
('7501001000066', 'Naproxeno GI 550 mg', 'Naproxeno sódico', 'Caja c/12 tabletas', '550 mg', 1, 1, 'GENERICO', 'VENTA_LIBRE', 22.00, 45.00, 0.00),
('7501001000073', 'Dolac 10 mg', 'Ketorolaco trometamina', 'Caja c/10 tabletas', '10 mg', 11, 1, 'PATENTE', 'RECETA', 110.00, 175.00, 0.00),
('7501001000080', 'Ketorolaco GI 10 mg', 'Ketorolaco trometamina', 'Caja c/10 tabletas', '10 mg', 1, 1, 'GENERICO', 'RECETA', 18.00, 38.00, 0.00),
('7501001000097', 'Voltaren 100 mg', 'Diclofenaco sódico', 'Caja c/10 grageas', '100 mg', 4, 1, 'PATENTE', 'VENTA_LIBRE', 88.00, 139.00, 0.00),
('7501001000103', 'Aspirina Protect 100 mg', 'Ácido acetilsalicílico', 'Caja c/28 tabletas', '100 mg', 3, 1, 'PATENTE', 'VENTA_LIBRE', 54.00, 89.00, 0.00),

-- Antibioticos (RECETA_RETENIDA)
('7501002000110', 'Amoxil 500 mg', 'Amoxicilina', 'Caja c/12 cápsulas', '500 mg', 10, 2, 'PATENTE', 'RECETA_RETENIDA', 85.00, 135.00, 0.00),
('7501002000127', 'Amoxicilina GI 500 mg', 'Amoxicilina', 'Caja c/12 cápsulas', '500 mg', 8, 2, 'GENERICO', 'RECETA_RETENIDA', 24.00, 49.00, 0.00),
('7501002000134', 'Augmentin 12h 875/125 mg', 'Amoxicilina / Ácido clavulánico', 'Caja c/10 tabletas', '875/125 mg', 10, 2, 'PATENTE', 'RECETA_RETENIDA', 210.00, 329.00, 0.00),
('7501002000141', 'Amoxicilina/Clavulanato GI', 'Amoxicilina / Ácido clavulánico', 'Caja c/10 tabletas', '875/125 mg', 8, 2, 'GENERICO', 'RECETA_RETENIDA', 62.00, 115.00, 0.00),
('7501002000158', 'Azitrocin 500 mg', 'Azitromicina', 'Caja c/3 tabletas', '500 mg', 10, 2, 'PATENTE', 'RECETA_RETENIDA', 155.00, 245.00, 0.00),
('7501002000165', 'Azitromicina GI 500 mg', 'Azitromicina', 'Caja c/3 tabletas', '500 mg', 8, 2, 'GENERICO', 'RECETA_RETENIDA', 36.00, 72.00, 0.00),
('7501002000172', 'Ciproxina 500 mg', 'Ciprofloxacino', 'Caja c/8 tabletas', '500 mg', 3, 2, 'PATENTE', 'RECETA_RETENIDA', 130.00, 210.00, 0.00),
('7501002000189', 'Ciprofloxacino GI 500 mg', 'Ciprofloxacino', 'Caja c/8 tabletas', '500 mg', 1, 2, 'GENERICO', 'RECETA_RETENIDA', 26.00, 54.00, 0.00),
('7501002000196', 'Ceftriaxona GI 1 g IM', 'Ceftriaxona', 'Frasco ámpula c/diluyente', '1 g', 1, 2, 'GENERICO', 'RECETA_RETENIDA', 32.00, 68.00, 0.00),
('7501002000202', 'Cefalexina GI 500 mg', 'Cefalexina', 'Caja c/20 cápsulas', '500 mg', 8, 2, 'GENERICO', 'RECETA_RETENIDA', 44.00, 88.00, 0.00),

-- Respiratorios y Antigripales
('7501003000219', 'Sensibit 10 mg', 'Loratadina', 'Caja c/10 tabletas', '10 mg', 2, 3, 'PATENTE', 'VENTA_LIBRE', 65.00, 108.00, 0.00),
('7501003000226', 'Loratadina GI 10 mg', 'Loratadina', 'Caja c/10 tabletas', '10 mg', 7, 3, 'GENERICO', 'VENTA_LIBRE', 12.00, 26.00, 0.00),
('7501003000233', 'Antiflu-Des', 'Amantadina / Clorfenamina / Paracetamol', 'Caja c/24 cápsulas', '50/3/300 mg', 5, 3, 'PATENTE', 'VENTA_LIBRE', 105.00, 169.00, 0.00),
('7501003000240', 'Mucosolvan Jarabe', 'Ambroxol', 'Frasco 120 ml', '300 mg/100 ml', 4, 3, 'PATENTE', 'VENTA_LIBRE', 82.00, 132.00, 0.00),
('7501003000257', 'Ambroxol GI Jarabe', 'Ambroxol', 'Frasco 120 ml', '300 mg/100 ml', 7, 3, 'GENERICO', 'VENTA_LIBRE', 20.00, 42.00, 0.00),
('7501003000264', 'Salbutamol Aerosol', 'Salbutamol', 'Inhalador 200 dosis', '100 mcg', 1, 3, 'GENERICO', 'RECETA', 45.00, 89.00, 0.00),

-- Gastrointestinales
('7501004000271', 'Genoprazol 20 mg', 'Omeprazol', 'Caja c/14 cápsulas', '20 mg', 9, 4, 'PATENTE', 'VENTA_LIBRE', 55.00, 94.00, 0.00),
('7501004000288', 'Omeprazol GI 20 mg', 'Omeprazol', 'Caja c/14 cápsulas', '20 mg', 7, 4, 'GENERICO', 'VENTA_LIBRE', 15.00, 32.00, 0.00),
('7501004000295', 'Buscapina 10 mg', 'Butilhioscina', 'Caja c/10 grageas', '10 mg', 4, 4, 'PATENTE', 'VENTA_LIBRE', 78.00, 125.00, 0.00),
('7501004000301', 'Butilhioscina GI 10 mg', 'Butilhioscina', 'Caja c/10 tabletas', '10 mg', 1, 4, 'GENERICO', 'VENTA_LIBRE', 18.00, 39.00, 0.00),
('7501004000318', 'Pepto-Bismol Suspensión', 'Subsalicilato de bismuto', 'Frasco 236 ml', '1.75 g/100 ml', 9, 4, 'PATENTE', 'VENTA_LIBRE', 76.00, 124.00, 0.00),
('7501004000325', 'Electrolit Fresa 625 ml', 'Electrolitos orales', 'Botella 625 ml', '625 ml', 1, 4, 'PATENTE', 'VENTA_LIBRE', 18.50, 28.00, 0.00),

-- Cardiometabolicos
('7501005000332', 'Losartán GI 50 mg', 'Losartán potásico', 'Caja c/30 tabletas', '50 mg', 6, 5, 'GENERICO', 'RECETA', 28.00, 59.00, 0.00),
('7501005000349', 'Metformina GI 850 mg', 'Metformina', 'Caja c/30 tabletas', '850 mg', 6, 5, 'GENERICO', 'RECETA', 22.00, 48.00, 0.00),
('7501005000356', 'Atorvastatina GI 20 mg', 'Atorvastatina', 'Caja c/20 tabletas', '20 mg', 6, 5, 'GENERICO', 'RECETA', 38.00, 79.00, 0.00),
('7501005000363', 'Captopril GI 25 mg', 'Captopril', 'Caja c/30 tabletas', '25 mg', 1, 5, 'GENERICO', 'RECETA', 16.00, 36.00, 0.00),

-- Controlados (Grupos II y III)
('7501006000370', 'Rivotril 2 mg', 'Clonazepam', 'Caja c/30 tabletas', '2 mg', 11, 6, 'PATENTE', 'CONTROLADO_G2', 195.00, 315.00, 0.00),
('7501006000387', 'Clonazepam GI 2 mg', 'Clonazepam', 'Caja c/30 tabletas', '2 mg', 1, 6, 'GENERICO', 'CONTROLADO_G2', 65.00, 125.00, 0.00),
('7501006000394', 'Tafil 0.5 mg', 'Alprazolam', 'Caja c/30 tabletas', '0.5 mg', 10, 6, 'PATENTE', 'CONTROLADO_G2', 240.00, 385.00, 0.00),
('7501006000400', 'Tramadol GI 50 mg', 'Tramadol', 'Caja c/10 cápsulas', '50 mg', 1, 6, 'GENERICO', 'CONTROLADO_G3', 42.00, 84.00, 0.00),
('7501006000417', 'Diazepam GI 10 mg', 'Diazepam', 'Caja c/20 tabletas', '10 mg', 1, 6, 'GENERICO', 'CONTROLADO_G2', 35.00, 72.00, 0.00),

-- Vitaminas y Suplementos (IVA 16% para suplementos)
('7501007000424', 'Bedoyecta Tri Inyectable', 'Complejo B', 'Caja c/5 jeringas', '100/50/10 mg', 6, 7, 'PATENTE', 'VENTA_LIBRE', 145.00, 229.00, 0.00),
('7501007000431', 'Redoxon Efervescente', 'Ácido ascórbico (Vitamina C)', 'Tubo c/10 tabletas', '1 g', 3, 7, 'PATENTE', 'VENTA_LIBRE', 58.00, 95.00, 16.00),
('7501007000448', 'Vitamina D3 4000 UI', 'Colecalciferol', 'Frasco c/30 cápsulas', '4000 UI', 9, 7, 'INSUMO', 'VENTA_LIBRE', 72.00, 129.00, 16.00),

-- Material de Curacion e Higiene (IVA 16%)
('7501008000455', 'Alcohol Etílico 70% 500 ml', 'Alcohol etílico desnaturalizado', 'Botella 500 ml', '70%', 12, 8, 'INSUMO', 'VENTA_LIBRE', 19.00, 36.00, 16.00),
('7501008000462', 'Gasa Estéril 10x10 cm', 'Algodón tejido', 'Paquete c/10 piezas', '10x10 cm', 12, 8, 'INSUMO', 'VENTA_LIBRE', 14.00, 28.00, 16.00),
('7501008000479', 'Venda Elástica 10 cm', 'Algodón / Elastano', 'Rollo 5 m', '10 cm', 12, 8, 'INSUMO', 'VENTA_LIBRE', 12.00, 25.00, 16.00),
('7501008000486', 'Gel Antibacterial 250 ml', 'Alcohol isopropílico', 'Envase 250 ml', '70%', 9, 9, 'INSUMO', 'VENTA_LIBRE', 22.00, 42.00, 16.00),
('7501009000493', 'Bepanthen Pomada 30 g', 'Dexpantenol', 'Tubo 30 g', '5%', 3, 10, 'PATENTE', 'VENTA_LIBRE', 88.00, 142.00, 0.00),
('7501009000509', 'Lágrimas Artificiales 15 ml', 'Hipromelosa', 'Frasco gotero 15 ml', '0.5%', 1, 10, 'GENERICO', 'VENTA_LIBRE', 26.00, 54.00, 0.00);

-- 7. CONFIGURACION POR SUCURSAL (STOCK MINIMO Y ANAQUEL)
INSERT INTO producto_sucursal_config (sucursal_id, producto_id, stock_minimo, ubicacion_anaquel)
SELECT s.id, p.id,
       CASE WHEN p.control_sanitario LIKE 'CONTROLADO%' THEN 3 ELSE 10 END,
       CONCAT('A', LPAD(p.categoria_id, 2, '0'), '-E', LPAD((p.id % 5) + 1, 2, '0'))
FROM sucursales s
CROSS JOIN productos p;

-- Precios especiales en Sucursal 3 (zona comercial)
INSERT INTO precios_sucursal (sucursal_id, producto_id, precio_venta, actualizado_por_id) VALUES
(3, 1, 84.00, 2),
(3, 32, 31.00, 2),
(3, 45, 39.00, 2);

-- 8. LOTES INICIALES EN LAS 3 SUCURSALES
-- Lotes vigentes regulares para los 50 productos en las 3 sucursales
INSERT INTO lotes (sucursal_id, producto_id, numero_lote, fecha_caducidad, cantidad_inicial, cantidad_actual, costo_unitario)
SELECT
    s.id,
    p.id,
    CONCAT('L', s.clave, '-', LPAD(p.id, 3, '0'), '-A'),
    DATE_ADD(CURDATE(), INTERVAL (180 + (p.id * 5)) DAY),
    CASE WHEN s.id = 1 THEN 40 WHEN s.id = 2 THEN 25 ELSE 18 END,
    CASE WHEN s.id = 1 THEN 40 WHEN s.id = 2 THEN 25 ELSE 18 END,
    p.precio_compra_base
FROM sucursales s
CROSS JOIN productos p;

-- Lotes adicionales para probar FEFO, alertas de caducidad (30/60/90 dias) y bloqueo de caducados
INSERT INTO lotes (sucursal_id, producto_id, numero_lote, fecha_caducidad, cantidad_inicial, cantidad_actual, costo_unitario) VALUES
-- Lote proximo a caducar en 18 dias (debe salir primero por FEFO en SUC01)
(1, 2, 'L-FEFO-18D', DATE_ADD(CURDATE(), INTERVAL 18 DAY), 12, 12, 13.50),
-- Lote proximo a caducar en 45 dias (alerta 60 dias en SUC01)
(1, 12, 'L-FEFO-45D', DATE_ADD(CURDATE(), INTERVAL 45 DAY), 8, 8, 23.00),
-- Lote proximo a caducar en 75 dias (alerta 90 dias en SUC02)
(2, 22, 'L-FEFO-75D', DATE_ADD(CURDATE(), INTERVAL 75 DAY), 15, 15, 11.50),
-- Lote YA CADUCADO (debe bloquearse en POS en SUC01)
(1, 1, 'L-CADUCADO-01', DATE_SUB(CURDATE(), INTERVAL 10 DAY), 5, 5, 48.00);

-- Dejar algunos productos con stock bajo en SUC02 y SUC03 para probar alertas y sugerencias de traspaso
UPDATE lotes SET cantidad_actual = 3 WHERE sucursal_id = 2 AND producto_id IN (2, 12, 28);
UPDATE lotes SET cantidad_actual = 0 WHERE sucursal_id = 3 AND producto_id IN (1, 11);

-- 9. PROVEEDORES
INSERT INTO proveedores (razon_social, nombre_comercial, rfc, contacto_nombre, telefono, email, dias_credito, condiciones) VALUES
('Nadro S.A.P.I. de C.V.', 'Nadro Distribución', 'NAD850101AB1', 'Lic. Fernando Castillo', '55-5292-4300', 'ventas@nadro-demo.mx', 30, 'Entrega 24h en CDMX y Edo. Mex.'),
('Marzam S.A. de C.V.', 'Grupo Marzam', 'MAR900512CD2', 'Ing. Gabriela Ruiz', '55-5140-6000', 'pedidos@marzam-demo.mx', 21, 'Pedido mínimo $3,500 MXN'),
('Fármacos Especializados S.A. de C.V.', 'FESA', 'FES950820EF3', 'Q.F.B. Arturo Salinas', '55-5278-4500', 'controlados@fesa-demo.mx', 15, 'Especialistas en red fría y controlados');

-- 10. CLIENTES (GLOBALES CON CREDITO DE CADENA)
INSERT INTO clientes (sucursal_registro_id, nombre_completo, telefono, email, direccion, credito_activo, limite_credito, saldo_actual, dias_credito) VALUES
(1, 'Juan Pérez Domínguez', '722-301-1122', 'juan.perez@correo.mx', 'Calle Hidalgo 45, Toluca', 1, 2000.00, 450.00, 15),
(2, 'María Guadalupe Ortiz', '722-415-3344', 'lupita.ortiz@correo.mx', 'Av. Juárez 89, Toluca', 1, 1500.00, 0.00, 15),
(3, 'Clínica Dental Metepec S.C.', '722-520-9988', 'compras@dentalmetepec.mx', 'Av. Tecnológico 210, Metepec', 1, 10000.00, 1200.00, 30),
(1, 'Público General', '000-000-0000', NULL, NULL, 0, 0.00, 0.00, 0);

-- 11. CAJAS POR SUCURSAL
INSERT INTO cajas (sucursal_id, nombre) VALUES
(1, 'Caja 1 - Mostrador Principal'),
(1, 'Caja 2 - Rápida'),
(2, 'Caja 1 - Principal'),
(3, 'Caja 1 - Principal');

-- 12. TURNOS Y VENTAS DE EJEMPLO (PARA PROBAR CREDITO MULTI-SUCURSAL)
INSERT INTO turnos_caja (sucursal_id, caja_id, folio, usuario_id, fondo_inicial, total_efectivo_esperado, total_credito_esperado, estado) VALUES
(1, 1, 'SUC01-CRT-000001', 5, 1000.00, 79.00, 250.00, 'ABIERTO'),
(2, 3, 'SUC02-CRT-000001', 9, 1000.00, 0.00, 200.00, 'ABIERTO');

UPDATE folios_consecutivos SET ultimo_numero = 1 WHERE sucursal_id IN (1, 2) AND tipo_documento = 'CORTE';

-- Cliente 1 (Juan Perez) compra a credito $250 en SUC01 y $200 en SUC02 -> saldo acumulado = $450
INSERT INTO ventas (sucursal_id, turno_caja_id, folio, cliente_id, usuario_id, subtotal, descuento_total, iva_total, total, forma_pago, fecha_vencimiento_credito, estado) VALUES
(1, 1, 'SUC01-000001', 1, 5, 250.00, 0.00, 0.00, 250.00, 'CREDITO', DATE_ADD(CURDATE(), INTERVAL 15 DAY), 'COMPLETADA'),
(2, 2, 'SUC02-000001', 1, 9, 200.00, 0.00, 0.00, 200.00, 'CREDITO', DATE_ADD(CURDATE(), INTERVAL 15 DAY), 'COMPLETADA');

UPDATE folios_consecutivos SET ultimo_numero = 1 WHERE sucursal_id IN (1, 2) AND tipo_documento = 'VENTA';
