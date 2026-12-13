USE farmacia_mx;

-- 1. Verificar conteos base (debe dar 3 sucursales, 14 usuarios, 50 productos)
SELECT
    (SELECT COUNT(*) FROM sucursales) AS sucursales,
    (SELECT COUNT(*) FROM usuarios) AS usuarios,
    (SELECT COUNT(*) FROM productos) AS productos,
    (SELECT COUNT(*) FROM lotes) AS lotes;

-- 2. Verificar alertas de caducidad (debe mostrar los 4 lotes de prueba: CADUCADO, 30, 60 y 90 dias)
SELECT sucursal_clave, nombre_comercial, numero_lote, dias_restantes, nivel_alerta
FROM v_alertas_caducidad
ORDER BY dias_restantes ASC;

-- 3. Verificar stock bajo en SUC02 y SUC03
SELECT sucursal_clave, nombre_comercial, stock_disponible, stock_minimo
FROM v_alertas_stock_bajo;

-- 4. Verificar credito multi-sucursal acumulado del cliente Juan Perez ($450 = $250 SUC01 + $200 SUC02)
SELECT * FROM v_resumen_credito_clientes WHERE cliente_id = 1;
