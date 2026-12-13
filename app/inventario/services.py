from app.db import execute, get_db, transaction

PREFIJOS_FOLIO = {
    "VENTA": "",
    "CORTE": "CRT",
    "TRASPASO": "TRP",
    "ORDEN_COMPRA": "OC",
    "RECEPCION": "REC",
    "CONTEO": "CNT",
}

TIPOS_SALIDA_FEFO = (
    "SALIDA_VENTA",
    "SALIDA_TRASPASO",
    "SALIDA_MERMA",
    "SALIDA_AJUSTE",
)


def generar_folio(sucursal_id: int, tipo_documento: str, conn=None) -> str:
    """Bloquea folios_consecutivos con FOR UPDATE, incrementa y retorna el folio con prefijo de sucursal."""
    if tipo_documento not in PREFIJOS_FOLIO:
        raise ValueError(f"Tipo de documento de folio no soportado: {tipo_documento}")

    db_conn = conn or get_db()
    with db_conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT fc.ultimo_numero, s.clave
            FROM folios_consecutivos fc
            INNER JOIN sucursales s ON s.id = fc.sucursal_id
            WHERE fc.sucursal_id = %s AND fc.tipo_documento = %s
            FOR UPDATE
            """,
            (sucursal_id, tipo_documento),
        )
        row = cursor.fetchone()

        if row is None:
            cursor.execute(
                "SELECT clave FROM sucursales WHERE id = %s LIMIT 1",
                (sucursal_id,),
            )
            suc = cursor.fetchone()
            if suc is None:
                raise ValueError(f"Sucursal no encontrada (id={sucursal_id}).")
            cursor.execute(
                """
                INSERT INTO folios_consecutivos (sucursal_id, tipo_documento, ultimo_numero)
                VALUES (%s, %s, 0)
                """,
                (sucursal_id, tipo_documento),
            )
            cursor.execute(
                """
                SELECT fc.ultimo_numero, s.clave
                FROM folios_consecutivos fc
                INNER JOIN sucursales s ON s.id = fc.sucursal_id
                WHERE fc.sucursal_id = %s AND fc.tipo_documento = %s
                FOR UPDATE
                """,
                (sucursal_id, tipo_documento),
            )
            row = cursor.fetchone()

        nuevo_numero = int(row["ultimo_numero"]) + 1
        clave = row["clave"]

        cursor.execute(
            """
            UPDATE folios_consecutivos
            SET ultimo_numero = %s
            WHERE sucursal_id = %s AND tipo_documento = %s
            """,
            (nuevo_numero, sucursal_id, tipo_documento),
        )

    prefijo = PREFIJOS_FOLIO[tipo_documento]
    if prefijo:
        return f"{clave}-{prefijo}-{nuevo_numero:06d}"
    return f"{clave}-{nuevo_numero:06d}"


def descontar_fefo(
    sucursal_id: int,
    producto_id: int,
    cantidad: int,
    tipo_movimiento: str,
    usuario_id: int,
    referencia_tipo=None,
    referencia_id=None,
    motivo=None,
) -> list[dict]:
    """
    Descuenta inventario en orden FEFO (fecha_caducidad ASC, id ASC) usando FOR UPDATE.
    Nunca descuenta lotes caducados (fecha_caducidad < CURDATE()).
    Debe ejecutarse dentro de una transaccion (o abre una automaticamente).
    """
    try:
        cantidad_int = int(cantidad)
    except (TypeError, ValueError) as exc:
        raise ValueError("La cantidad a descontar debe ser un número entero positivo.") from exc

    if cantidad_int <= 0:
        raise ValueError("La cantidad a descontar debe ser mayor a cero.")

    if tipo_movimiento not in TIPOS_SALIDA_FEFO:
        raise ValueError(f"Tipo de movimiento de salida FEFO inválido: {tipo_movimiento}")

    afectados: list[dict] = []

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, numero_lote, fecha_caducidad, cantidad_actual, costo_unitario
                FROM lotes
                WHERE sucursal_id = %s
                  AND producto_id = %s
                  AND activo = 1
                  AND cantidad_actual > 0
                  AND fecha_caducidad >= CURDATE()
                ORDER BY fecha_caducidad ASC, id ASC
                FOR UPDATE
                """,
                (sucursal_id, producto_id),
            )
            lotes_vigentes = cursor.fetchall()

            total_disponible = sum(int(lote["cantidad_actual"]) for lote in lotes_vigentes)
            if total_disponible < cantidad_int:
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(cantidad_actual), 0) AS total_caducado
                    FROM lotes
                    WHERE sucursal_id = %s
                      AND producto_id = %s
                      AND activo = 1
                      AND cantidad_actual > 0
                      AND fecha_caducidad < CURDATE()
                    """,
                    (sucursal_id, producto_id),
                )
                cad_row = cursor.fetchone()
                total_caducado = int(cad_row["total_caducado"]) if cad_row else 0

                if total_disponible == 0 and total_caducado > 0:
                    raise ValueError(
                        "No hay stock vigente disponible para este producto; "
                        f"existen {total_caducado} unidades en lotes caducados bloqueados para salida."
                    )
                raise ValueError(
                    f"Stock vigente insuficiente: se solicitaron {cantidad_int} unidades "
                    f"y solo hay {total_disponible} disponibles en lotes vigentes."
                )

            restante = cantidad_int
            for lote in lotes_vigentes:
                if restante <= 0:
                    break

                stock_anterior = int(lote["cantidad_actual"])
                tomar = min(restante, stock_anterior)
                stock_nuevo = stock_anterior - tomar

                execute(
                    "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                    (stock_nuevo, lote["id"]),
                    commit=False,
                )

                execute(
                    """
                    INSERT INTO movimientos_inventario (
                        sucursal_id,
                        lote_id,
                        producto_id,
                        tipo,
                        cantidad,
                        stock_anterior,
                        stock_nuevo,
                        costo_unitario,
                        referencia_tipo,
                        referencia_id,
                        motivo,
                        usuario_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        sucursal_id,
                        lote["id"],
                        producto_id,
                        tipo_movimiento,
                        tomar,
                        stock_anterior,
                        stock_nuevo,
                        lote["costo_unitario"],
                        referencia_tipo,
                        referencia_id,
                        motivo,
                        usuario_id,
                    ),
                    commit=False,
                )

                afectados.append(
                    {
                        "lote_id": lote["id"],
                        "numero_lote": lote["numero_lote"],
                        "cantidad": tomar,
                        "costo_unitario": lote["costo_unitario"],
                        "fecha_caducidad": lote["fecha_caducidad"],
                    }
                )
                restante -= tomar

    return afectados
