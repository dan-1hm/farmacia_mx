import csv
import io
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.db import query_all, query_one

Q2 = Decimal("0.01")

REPORTES_DISPONIBLES = (
    ("ventas_producto", "Ventas por producto"),
    ("ventas_cajero", "Ventas por cajero"),
    ("ventas_pago", "Ventas por forma de pago"),
    ("utilidad", "Utilidad bruta"),
    ("mermas", "Mermas y caducados"),
    ("cuentas", "Compras, CxP y CxC"),
    ("traspasos", "Traspasos y diferencias"),
)

REPORTES_MAPA = dict(REPORTES_DISPONIBLES)


def _dec(valor) -> Decimal:
    if valor is None:
        return Decimal("0.00")
    return Decimal(str(valor)).quantize(Q2, rounding=ROUND_HALF_UP)


def _placeholders(items: list) -> str:
    return ", ".join(["%s"] * len(items))


def obtener_datos_dashboard(user: dict, sucursal_activa_id: int, dias_grafica: int = 30) -> dict:
    es_directivo = bool(
        user.get("rol_clave") in ("DUENO", "ADMIN_GENERAL")
        and user.get("acceso_todas_sucursales")
    )
    es_gerente = user.get("rol_clave") == "GERENTE"
    puede_ver_graficas = es_directivo or es_gerente

    if dias_grafica not in (7, 30):
        dias_grafica = 30

    if es_directivo:
        sucs = query_all("SELECT id FROM sucursales WHERE activa = 1 ORDER BY id ASC")
        suc_ids = [int(s["id"]) for s in sucs] or [int(sucursal_activa_id)]
    else:
        suc_ids = [int(sucursal_activa_id)]

    ph = _placeholders(suc_ids)
    params_suc = tuple(suc_ids)

    hoy = date.today()
    inicio_periodo = hoy - timedelta(days=dias_grafica - 1)

    # 1. KPIs del dia
    kpi_hoy_row = query_one(
        f"""
        SELECT
            COUNT(*) AS ventas_conteo,
            COALESCE(SUM(total), 0) AS ventas_monto
        FROM ventas
        WHERE sucursal_id IN ({ph})
          AND estado <> 'CANCELADA'
          AND DATE(fecha) = CURDATE()
        """,
        params_suc,
    )
    ventas_hoy_conteo = int(kpi_hoy_row["ventas_conteo"]) if kpi_hoy_row else 0
    ventas_hoy_monto = _dec(kpi_hoy_row["ventas_monto"] if kpi_hoy_row else 0)
    ticket_promedio_hoy = (
        (ventas_hoy_monto / Decimal(ventas_hoy_conteo)).quantize(Q2, rounding=ROUND_HALF_UP)
        if ventas_hoy_conteo > 0
        else Decimal("0.00")
    )

    # 2. Alertas de stock bajo y caducidad
    alertas_stock_bajo = query_all(
        f"""
        SELECT sucursal_clave, producto_id, nombre_comercial, stock_disponible, stock_minimo, ubicacion_anaquel
        FROM v_alertas_stock_bajo
        WHERE sucursal_id IN ({ph})
        ORDER BY stock_disponible ASC, sucursal_clave ASC
        LIMIT 10
        """,
        params_suc,
    )
    total_stock_bajo = int(
        query_one(
            f"SELECT COUNT(*) AS total FROM v_alertas_stock_bajo WHERE sucursal_id IN ({ph})",
            params_suc,
        )["total"]
    )

    alertas_caducidad = query_all(
        f"""
        SELECT sucursal_clave, producto_id, nombre_comercial, numero_lote, fecha_caducidad,
               cantidad_actual, dias_restantes, nivel_alerta
        FROM v_alertas_caducidad
        WHERE sucursal_id IN ({ph})
        ORDER BY dias_restantes ASC
        LIMIT 10
        """,
        params_suc,
    )
    total_caducidad = int(
        query_one(
            f"SELECT COUNT(*) AS total FROM v_alertas_caducidad WHERE sucursal_id IN ({ph})",
            params_suc,
        )["total"]
    )

    # 3. Creditos vencidos
    creditos_vencidos = query_all(
        f"""
        SELECT
            v.id AS venta_id,
            v.folio,
            s.clave AS sucursal_clave,
            c.id AS cliente_id,
            c.nombre_completo,
            c.telefono,
            v.total AS monto_venta,
            c.saldo_actual,
            v.fecha_vencimiento_credito,
            DATEDIFF(CURDATE(), v.fecha_vencimiento_credito) AS dias_vencidos
        FROM ventas v
        INNER JOIN clientes c ON c.id = v.cliente_id
        INNER JOIN sucursales s ON s.id = v.sucursal_id
        WHERE v.sucursal_id IN ({ph})
          AND v.forma_pago = 'CREDITO'
          AND v.estado = 'COMPLETADA'
          AND v.fecha_vencimiento_credito < CURDATE()
          AND c.saldo_actual > 0
        ORDER BY v.fecha_vencimiento_credito ASC
        LIMIT 10
        """,
        params_suc,
    )

    # 4. Top 10 productos mas vendidos (ultimos 30 dias)
    top_10_productos = query_all(
        f"""
        SELECT
            p.id AS producto_id,
            p.nombre_comercial,
            p.sustancia_activa,
            SUM(vd.cantidad - vd.cantidad_devuelta) AS unidades,
            COALESCE(SUM(vd.subtotal_linea + vd.iva_linea), 0) AS total_vendido
        FROM ventas_detalle vd
        INNER JOIN ventas v ON v.id = vd.venta_id
        INNER JOIN productos p ON p.id = vd.producto_id
        WHERE v.sucursal_id IN ({ph})
          AND v.estado <> 'CANCELADA'
          AND DATE(v.fecha) >= %s
        GROUP BY p.id, p.nombre_comercial, p.sustancia_activa
        HAVING SUM(vd.cantidad - vd.cantidad_devuelta) > 0
        ORDER BY unidades DESC, total_vendido DESC
        LIMIT 10
        """,
        (*params_suc, inicio_periodo.isoformat()),
    )

    # 5. Serie de ventas por dia para Chart.js
    serie_labels = []
    serie_montos = []
    if puede_ver_graficas:
        filas_dias = query_all(
            f"""
            SELECT DATE(fecha) AS dia, COALESCE(SUM(total), 0) AS total_dia
            FROM ventas
            WHERE sucursal_id IN ({ph})
              AND estado <> 'CANCELADA'
              AND DATE(fecha) >= %s
            GROUP BY DATE(fecha)
            ORDER BY dia ASC
            """,
            (*params_suc, inicio_periodo.isoformat()),
        )
        mapa_dias = {str(r["dia"]): float(r["total_dia"]) for r in filas_dias}
        for offset in range(dias_grafica):
            d = inicio_periodo + timedelta(days=offset)
            serie_labels.append(d.strftime("%d/%m"))
            serie_montos.append(round(mapa_dias.get(d.isoformat(), 0.0), 2))

    top_5_labels = [p["nombre_comercial"] for p in top_10_productos[:5]]
    top_5_unidades = [int(p["unidades"]) for p in top_10_productos[:5]]

    # 6. Comparativa entre sucursales (solo Panel de Direccion)
    comparativa_sucursales = []
    if es_directivo:
        comparativa_sucursales = query_all(
            """
            SELECT
                s.id AS sucursal_id,
                s.clave AS sucursal_clave,
                s.nombre AS sucursal_nombre,
                COALESCE(vt.tickets, 0) AS tickets,
                COALESCE(vt.ventas_total, 0) AS ventas_total,
                CASE WHEN COALESCE(vt.tickets, 0) > 0
                     THEN ROUND(vt.ventas_total / vt.tickets, 2)
                     ELSE 0.00 END AS ticket_promedio,
                COALESCE(ut.utilidad_bruta, 0) AS utilidad_bruta,
                COALESCE(mr.mermas_monto, 0) AS mermas_monto,
                COALESCE(cad.por_caducar, 0) AS productos_por_caducar,
                COALESCE(cred.credito_pendiente, 0) AS credito_por_cobrar
            FROM sucursales s
            LEFT JOIN (
                SELECT sucursal_id, COUNT(*) AS tickets, SUM(total) AS ventas_total
                FROM ventas
                WHERE estado <> 'CANCELADA' AND DATE(fecha) >= %s
                GROUP BY sucursal_id
            ) vt ON vt.sucursal_id = s.id
            LEFT JOIN (
                SELECT
                    v.sucursal_id,
                    SUM(
                        CASE WHEN vd.cantidad > 0
                             THEN (vd.subtotal_linea * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad)
                                  - (vd.costo_unitario * (vd.cantidad - vd.cantidad_devuelta))
                             ELSE 0 END
                    ) AS utilidad_bruta
                FROM ventas_detalle vd
                INNER JOIN ventas v ON v.id = vd.venta_id
                WHERE v.estado <> 'CANCELADA' AND DATE(v.fecha) >= %s
                GROUP BY v.sucursal_id
            ) ut ON ut.sucursal_id = s.id
            LEFT JOIN (
                SELECT sucursal_id, SUM(cantidad * costo_unitario) AS mermas_monto
                FROM movimientos_inventario
                WHERE tipo IN ('SALIDA_MERMA', 'SALIDA_CADUCADO') AND DATE(fecha) >= %s
                GROUP BY sucursal_id
            ) mr ON mr.sucursal_id = s.id
            LEFT JOIN (
                SELECT sucursal_id, COUNT(*) AS por_caducar
                FROM v_alertas_caducidad
                GROUP BY sucursal_id
            ) cad ON cad.sucursal_id = s.id
            LEFT JOIN (
                SELECT v.sucursal_id, SUM(v.total) AS credito_pendiente
                FROM ventas v
                INNER JOIN clientes c ON c.id = v.cliente_id
                WHERE v.forma_pago = 'CREDITO'
                  AND v.estado = 'COMPLETADA'
                  AND c.saldo_actual > 0
                GROUP BY v.sucursal_id
            ) cred ON cred.sucursal_id = s.id
            WHERE s.activa = 1
            ORDER BY s.es_matriz DESC, s.id ASC
            """,
            (inicio_periodo.isoformat(), inicio_periodo.isoformat(), inicio_periodo.isoformat()),
        )

    return {
        "es_directivo": es_directivo,
        "es_gerente": es_gerente,
        "puede_ver_graficas": puede_ver_graficas,
        "dias_grafica": dias_grafica,
        "kpis": {
            "ventas_hoy_monto": ventas_hoy_monto,
            "ventas_hoy_conteo": ventas_hoy_conteo,
            "ticket_promedio_hoy": ticket_promedio_hoy,
            "total_stock_bajo": total_stock_bajo,
            "total_caducidad": total_caducidad,
            "total_creditos_vencidos": len(creditos_vencidos),
        },
        "alertas_stock_bajo": alertas_stock_bajo,
        "alertas_caducidad": alertas_caducidad,
        "creditos_vencidos": creditos_vencidos,
        "top_10_productos": top_10_productos,
        "chart_ventas": {"labels": serie_labels, "values": serie_montos},
        "chart_top5": {"labels": top_5_labels, "values": top_5_unidades},
        "comparativa_sucursales": comparativa_sucursales,
    }


def obtener_reporte(tipo: str, sucursal_ids: list[int], fecha_inicio: date, fecha_fin: date) -> dict:
    if tipo not in REPORTES_MAPA:
        raise ValueError(f"Tipo de reporte no soportado: {tipo}")

    titulo = REPORTES_MAPA[tipo]
    fi = fecha_inicio.isoformat()
    ff = fecha_fin.isoformat()

    if not sucursal_ids:
        return {
            "tipo": tipo,
            "titulo": titulo,
            "columnas": [],
            "filas": [],
            "registros": [],
            "resumen": {},
            "extra": {},
        }

    ph = _placeholders(sucursal_ids)
    params_base = (*sucursal_ids, fi, ff)

    if tipo == "ventas_producto":
        registros = query_all(
            f"""
            SELECT
                s.clave AS sucursal_clave,
                p.codigo_barras,
                p.nombre_comercial,
                SUM(vd.cantidad - vd.cantidad_devuelta) AS unidades,
                ROUND(SUM(vd.subtotal_linea * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad), 2) AS subtotal,
                ROUND(SUM(vd.iva_linea * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad), 2) AS iva,
                ROUND(SUM((vd.subtotal_linea + vd.iva_linea) * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad), 2) AS total,
                ROUND(SUM(vd.costo_unitario * (vd.cantidad - vd.cantidad_devuelta)), 2) AS costo,
                ROUND(
                    SUM(vd.subtotal_linea * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad)
                    - SUM(vd.costo_unitario * (vd.cantidad - vd.cantidad_devuelta)),
                    2
                ) AS utilidad
            FROM ventas_detalle vd
            INNER JOIN ventas v ON v.id = vd.venta_id
            INNER JOIN productos p ON p.id = vd.producto_id
            INNER JOIN sucursales s ON s.id = v.sucursal_id
            WHERE v.sucursal_id IN ({ph})
              AND v.estado <> 'CANCELADA'
              AND DATE(v.fecha) BETWEEN %s AND %s
              AND (vd.cantidad - vd.cantidad_devuelta) > 0
            GROUP BY s.clave, p.codigo_barras, p.nombre_comercial
            ORDER BY total DESC, unidades DESC
            """,
            params_base,
        )
        columnas = ["Sucursal", "Código", "Producto", "Unidades", "Subtotal", "IVA", "Total", "Costo", "Utilidad"]
        filas = [
            [
                r["sucursal_clave"],
                r["codigo_barras"],
                r["nombre_comercial"],
                int(r["unidades"]),
                float(_dec(r["subtotal"])),
                float(_dec(r["iva"])),
                float(_dec(r["total"])),
                float(_dec(r["costo"])),
                float(_dec(r["utilidad"])),
            ]
            for r in registros
        ]
        resumen = {
            "unidades": sum(int(r["unidades"]) for r in registros),
            "total": sum((_dec(r["total"]) for r in registros), Decimal("0.00")),
            "utilidad": sum((_dec(r["utilidad"]) for r in registros), Decimal("0.00")),
        }
        return {"tipo": tipo, "titulo": titulo, "columnas": columnas, "filas": filas, "registros": registros, "resumen": resumen, "extra": {}}

    if tipo == "ventas_cajero":
        registros = query_all(
            f"""
            SELECT
                s.clave AS sucursal_clave,
                u.username,
                u.nombre_completo,
                COUNT(v.id) AS tickets,
                COALESCE(SUM(v.total), 0) AS total_vendido,
                ROUND(COALESCE(AVG(v.total), 0), 2) AS ticket_promedio
            FROM ventas v
            INNER JOIN usuarios u ON u.id = v.usuario_id
            INNER JOIN sucursales s ON s.id = v.sucursal_id
            WHERE v.sucursal_id IN ({ph})
              AND v.estado <> 'CANCELADA'
              AND DATE(v.fecha) BETWEEN %s AND %s
            GROUP BY s.clave, u.username, u.nombre_completo
            ORDER BY total_vendido DESC
            """,
            params_base,
        )
        columnas = ["Sucursal", "Usuario", "Nombre", "Tickets", "Total vendido", "Ticket promedio"]
        filas = [
            [
                r["sucursal_clave"],
                r["username"],
                r["nombre_completo"],
                int(r["tickets"]),
                float(_dec(r["total_vendido"])),
                float(_dec(r["ticket_promedio"])),
            ]
            for r in registros
        ]
        resumen = {
            "tickets": sum(int(r["tickets"]) for r in registros),
            "total": sum((_dec(r["total_vendido"]) for r in registros), Decimal("0.00")),
        }
        return {"tipo": tipo, "titulo": titulo, "columnas": columnas, "filas": filas, "registros": registros, "resumen": resumen, "extra": {}}

    if tipo == "ventas_pago":
        registros = query_all(
            f"""
            SELECT
                v.forma_pago,
                COUNT(v.id) AS tickets,
                COALESCE(SUM(v.total), 0) AS total_vendido
            FROM ventas v
            WHERE v.sucursal_id IN ({ph})
              AND v.estado <> 'CANCELADA'
              AND DATE(v.fecha) BETWEEN %s AND %s
            GROUP BY v.forma_pago
            ORDER BY total_vendido DESC
            """,
            params_base,
        )
        gran_total = sum((_dec(r["total_vendido"]) for r in registros), Decimal("0.00"))
        for r in registros:
            r["porcentaje"] = (
                (_dec(r["total_vendido"]) * Decimal("100") / gran_total).quantize(Q2, rounding=ROUND_HALF_UP)
                if gran_total > Decimal("0.00")
                else Decimal("0.00")
            )
        columnas = ["Forma de pago", "Tickets", "Total vendido", "Participación (%)"]
        filas = [
            [
                r["forma_pago"],
                int(r["tickets"]),
                float(_dec(r["total_vendido"])),
                float(r["porcentaje"]),
            ]
            for r in registros
        ]
        resumen = {"tickets": sum(int(r["tickets"]) for r in registros), "total": gran_total}
        return {"tipo": tipo, "titulo": titulo, "columnas": columnas, "filas": filas, "registros": registros, "resumen": resumen, "extra": {}}

    if tipo == "utilidad":
        registros = query_all(
            f"""
            SELECT
                s.clave AS sucursal_clave,
                s.nombre AS sucursal_nombre,
                ROUND(COALESCE(SUM(vd.subtotal_linea * (vd.cantidad - vd.cantidad_devuelta) / vd.cantidad), 0), 2) AS ingresos_netos,
                ROUND(COALESCE(SUM(vd.costo_unitario * (vd.cantidad - vd.cantidad_devuelta)), 0), 2) AS costo_vendido
            FROM sucursales s
            LEFT JOIN ventas v
                ON v.sucursal_id = s.id
               AND v.estado <> 'CANCELADA'
               AND DATE(v.fecha) BETWEEN %s AND %s
            LEFT JOIN ventas_detalle vd
                ON vd.venta_id = v.id AND vd.cantidad > 0
            WHERE s.id IN ({ph})
            GROUP BY s.id, s.clave, s.nombre
            ORDER BY s.es_matriz DESC, s.id ASC
            """,
            (fi, ff, *sucursal_ids),
        )
        total_ingresos = Decimal("0.00")
        total_costo = Decimal("0.00")
        for r in registros:
            ing = _dec(r["ingresos_netos"])
            cos = _dec(r["costo_vendido"])
            util = (ing - cos).quantize(Q2, rounding=ROUND_HALF_UP)
            margen = (
                (util * Decimal("100") / ing).quantize(Q2, rounding=ROUND_HALF_UP)
                if ing > Decimal("0.00")
                else Decimal("0.00")
            )
            r["ingresos_netos"] = ing
            r["costo_vendido"] = cos
            r["utilidad_bruta"] = util
            r["margen_pct"] = margen
            total_ingresos += ing
            total_costo += cos

        total_utilidad = (total_ingresos - total_costo).quantize(Q2, rounding=ROUND_HALF_UP)
        margen_global = (
            (total_utilidad * Decimal("100") / total_ingresos).quantize(Q2, rounding=ROUND_HALF_UP)
            if total_ingresos > Decimal("0.00")
            else Decimal("0.00")
        )
        columnas = ["Sucursal", "Nombre", "Ingresos netos", "Costo vendido", "Utilidad bruta", "Margen (%)"]
        filas = [
            [
                r["sucursal_clave"],
                r["sucursal_nombre"],
                float(r["ingresos_netos"]),
                float(r["costo_vendido"]),
                float(r["utilidad_bruta"]),
                float(r["margen_pct"]),
            ]
            for r in registros
        ]
        resumen = {
            "ingresos_netos": total_ingresos,
            "costo_vendido": total_costo,
            "utilidad_bruta": total_utilidad,
            "margen_pct": margen_global,
        }
        return {"tipo": tipo, "titulo": titulo, "columnas": columnas, "filas": filas, "registros": registros, "resumen": resumen, "extra": {}}

    if tipo == "mermas":
        registros = query_all(
            f"""
            SELECT
                m.fecha,
                s.clave AS sucursal_clave,
                p.nombre_comercial,
                l.numero_lote,
                m.tipo,
                m.cantidad,
                m.costo_unitario,
                ROUND(m.cantidad * m.costo_unitario, 2) AS costo_perdido,
                m.motivo,
                u.username
            FROM movimientos_inventario m
            INNER JOIN sucursales s ON s.id = m.sucursal_id
            INNER JOIN productos p ON p.id = m.producto_id
            INNER JOIN lotes l ON l.id = m.lote_id
            INNER JOIN usuarios u ON u.id = m.usuario_id
            WHERE m.sucursal_id IN ({ph})
              AND m.tipo IN ('SALIDA_MERMA', 'SALIDA_CADUCADO')
              AND DATE(m.fecha) BETWEEN %s AND %s
            ORDER BY m.fecha DESC, m.id DESC
            """,
            params_base,
        )
        columnas = ["Fecha", "Sucursal", "Producto", "Lote", "Tipo", "Cantidad", "Costo unit.", "Costo perdido", "Motivo"]
        filas = [
            [
                r["fecha"].strftime("%Y-%m-%d %H:%M") if r["fecha"] else "",
                r["sucursal_clave"],
                r["nombre_comercial"],
                r["numero_lote"],
                r["tipo"],
                int(r["cantidad"]),
                float(_dec(r["costo_unitario"])),
                float(_dec(r["costo_perdido"])),
                r["motivo"] or "",
            ]
            for r in registros
        ]
        resumen = {
            "unidades": sum(int(r["cantidad"]) for r in registros),
            "costo_perdido": sum((_dec(r["costo_perdido"]) for r in registros), Decimal("0.00")),
        }
        return {"tipo": tipo, "titulo": titulo, "columnas": columnas, "filas": filas, "registros": registros, "resumen": resumen, "extra": {}}

    if tipo == "cuentas":
        cxp = query_all(
            f"""
            SELECT
                s.clave AS sucursal_clave,
                p.nombre_comercial AS proveedor,
                cxp.numero_factura,
                cxp.fecha_emision,
                cxp.fecha_vencimiento,
                cxp.monto_total,
                cxp.saldo_pendiente,
                cxp.estado
            FROM cuentas_por_pagar cxp
            INNER JOIN sucursales s ON s.id = cxp.sucursal_id
            INNER JOIN proveedores p ON p.id = cxp.proveedor_id
            WHERE cxp.sucursal_id IN ({ph})
              AND cxp.fecha_emision BETWEEN %s AND %s
            ORDER BY cxp.fecha_vencimiento ASC
            """,
            params_base,
        )
        cxc = query_all(
            """
            SELECT
                c.id AS cliente_id,
                c.nombre_completo,
                c.telefono,
                c.limite_credito,
                c.saldo_actual,
                (c.limite_credito - c.saldo_actual) AS disponible,
                c.dias_credito,
                COALESCE(ven.vencidas, 0) AS ventas_vencidas
            FROM clientes c
            LEFT JOIN (
                SELECT cliente_id, COUNT(*) AS vencidas
                FROM ventas
                WHERE forma_pago = 'CREDITO'
                  AND estado = 'COMPLETADA'
                  AND fecha_vencimiento_credito < CURDATE()
                GROUP BY cliente_id
            ) ven ON ven.cliente_id = c.id
            WHERE c.credito_activo = 1 AND c.activo = 1
            ORDER BY c.saldo_actual DESC, c.nombre_completo ASC
            """
        )
        ordenes_recibidas = query_one(
            f"""
            SELECT COUNT(*) AS total_oc, COALESCE(SUM(total), 0) AS monto_oc
            FROM ordenes_compra
            WHERE sucursal_id IN ({ph})
              AND estado IN ('PARCIAL', 'RECIBIDA')
              AND DATE(fecha_emision) BETWEEN %s AND %s
            """,
            params_base,
        )

        columnas = ["Tipo", "Sucursal", "Entidad", "Referencia", "Vencimiento", "Monto / Límite", "Saldo pendiente", "Estado"]
        filas = []
        for r in cxp:
            filas.append(
                [
                    "CxP",
                    r["sucursal_clave"],
                    r["proveedor"],
                    r["numero_factura"] or "-",
                    str(r["fecha_vencimiento"]),
                    float(_dec(r["monto_total"])),
                    float(_dec(r["saldo_pendiente"])),
                    r["estado"],
                ]
            )
        for c in cxc:
            estado_cxc = "VENCIDO" if int(c["ventas_vencidas"]) > 0 and _dec(c["saldo_actual"]) > 0 else ("CON SALDO" if _dec(c["saldo_actual"]) > 0 else "AL CORRIENTE")
            filas.append(
                [
                    "CxC",
                    "CADENA",
                    c["nombre_completo"],
                    c["telefono"],
                    f"{c['dias_credito']}d",
                    float(_dec(c["limite_credito"])),
                    float(_dec(c["saldo_actual"])),
                    estado_cxc,
                ]
            )

        resumen = {
            "ordenes_recibidas": int(ordenes_recibidas["total_oc"]) if ordenes_recibidas else 0,
            "monto_ordenes": _dec(ordenes_recibidas["monto_oc"] if ordenes_recibidas else 0),
            "saldo_cxp": sum((_dec(r["saldo_pendiente"]) for r in cxp), Decimal("0.00")),
            "saldo_cxc": sum((_dec(c["saldo_actual"]) for c in cxc), Decimal("0.00")),
        }
        return {
            "tipo": tipo,
            "titulo": titulo,
            "columnas": columnas,
            "filas": filas,
            "registros": cxp,
            "resumen": resumen,
            "extra": {"cxc": cxc},
        }

    # tipo == "traspasos"
    registros = query_all(
        f"""
        SELECT
            t.id,
            t.folio,
            t.fecha_solicitud,
            t.fecha_envio,
            t.fecha_recepcion,
            so.clave AS origen_clave,
            sd.clave AS destino_clave,
            t.estado,
            t.contiene_controlados,
            COUNT(td.id) AS partidas,
            COALESCE(SUM(td.cantidad_enviada), 0) AS total_enviada,
            COALESCE(SUM(td.cantidad_recibida), 0) AS total_recibida
        FROM traspasos t
        INNER JOIN sucursales so ON so.id = t.sucursal_origen_id
        INNER JOIN sucursales sd ON sd.id = t.sucursal_destino_id
        LEFT JOIN traspasos_detalle td ON td.traspaso_id = t.id
        WHERE (t.sucursal_origen_id IN ({ph}) OR t.sucursal_destino_id IN ({ph}))
          AND DATE(t.fecha_solicitud) BETWEEN %s AND %s
        GROUP BY
            t.id, t.folio, t.fecha_solicitud, t.fecha_envio, t.fecha_recepcion,
            so.clave, sd.clave, t.estado, t.contiene_controlados
        ORDER BY t.fecha_solicitud DESC, t.id DESC
        """,
        (*sucursal_ids, *sucursal_ids, fi, ff),
    )

    diferencias = query_all(
        f"""
        SELECT
            t.folio,
            so.clave AS origen_clave,
            sd.clave AS destino_clave,
            p.nombre_comercial,
            lo.numero_lote,
            td.cantidad_enviada,
            td.cantidad_recibida,
            (CAST(td.cantidad_recibida AS SIGNED) - CAST(td.cantidad_enviada AS SIGNED)) AS diferencia,
            td.motivo_diferencia
        FROM traspasos_detalle td
        INNER JOIN traspasos t ON t.id = td.traspaso_id
        INNER JOIN sucursales so ON so.id = t.sucursal_origen_id
        INNER JOIN sucursales sd ON sd.id = t.sucursal_destino_id
        INNER JOIN productos p ON p.id = td.producto_id
        LEFT JOIN lotes lo ON lo.id = td.lote_origen_id
        WHERE t.estado = 'CON_DIFERENCIA'
          AND (t.sucursal_origen_id IN ({ph}) OR t.sucursal_destino_id IN ({ph}))
          AND DATE(t.fecha_solicitud) BETWEEN %s AND %s
          AND td.cantidad_recibida <> td.cantidad_enviada
        ORDER BY t.fecha_recepcion DESC, td.id DESC
        """,
        (*sucursal_ids, *sucursal_ids, fi, ff),
    )

    columnas = ["Folio", "Fecha", "Origen", "Destino", "Estado", "Controlados", "Partidas", "Enviadas", "Recibidas"]
    filas = [
        [
            r["folio"],
            r["fecha_solicitud"].strftime("%Y-%m-%d %H:%M") if r["fecha_solicitud"] else "",
            r["origen_clave"],
            r["destino_clave"],
            r["estado"],
            "SI" if r["contiene_controlados"] else "NO",
            int(r["partidas"]),
            int(r["total_enviada"]),
            int(r["total_recibida"]),
        ]
        for r in registros
    ]
    resumen = {
        "total_traspasos": len(registros),
        "con_diferencia": sum(1 for r in registros if r["estado"] == "CON_DIFERENCIA"),
        "recibidos": sum(1 for r in registros if r["estado"] == "RECIBIDO"),
    }
    return {
        "tipo": tipo,
        "titulo": titulo,
        "columnas": columnas,
        "filas": filas,
        "registros": registros,
        "resumen": resumen,
        "extra": {"diferencias": diferencias},
    }


# ----------------------------------------------------------------------------
# EXPORTADORES: CSV, XLSX (openpyxl) y PDF (fpdf2)
# ----------------------------------------------------------------------------

def exportar_csv_bytes(columnas: list[str], filas: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columnas)
    for fila in filas:
        writer.writerow(fila)
    return buf.getvalue().encode("utf-8-sig")


def exportar_xlsx_bytes(titulo: str, subtitulo: str, columnas: list[str], filas: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Reporte"

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    title_font = Font(bold=True, size=13, color="162330")

    ws.append([titulo])
    ws["A1"].font = title_font
    ws.append([subtitulo])
    ws.append([])
    ws.append(columnas)

    for col_idx in range(1, len(columnas) + 1):
        cell = ws.cell(row=4, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for fila in filas:
        ws.append(fila)

    for col_idx, col_name in enumerate(columnas, start=1):
        max_len = len(str(col_name))
        for fila in filas:
            if col_idx - 1 < len(fila):
                max_len = max(max_len, len(str(fila[col_idx - 1])))
        col_letter = ws.cell(row=4, column=col_idx).column_letter
        ws.column_dimensions[col_letter].width = min(max_len + 4, 42)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _pdf_safe(texto) -> str:
    return str(texto if texto is not None else "").encode("latin-1", "replace").decode("latin-1")


def exportar_pdf_bytes(titulo: str, subtitulo: str, columnas: list[str], filas: list[list]) -> bytes:
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, _pdf_safe(f"Farmacia Salud MX - {titulo}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 6, _pdf_safe(subtitulo), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    if not columnas:
        pdf.cell(0, 8, _pdf_safe("Sin datos para el periodo seleccionado."))
    else:
        usable_w = pdf.w - pdf.l_margin - pdf.r_margin
        col_w = usable_w / max(len(columnas), 1)

        pdf.set_fill_color(15, 118, 110)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8)
        for col in columnas:
            pdf.cell(col_w, 7, _pdf_safe(str(col)[:24]), border=1, fill=True)
        pdf.ln()

        pdf.set_text_color(22, 35, 48)
        pdf.set_font("Helvetica", "", 8)
        if not filas:
            pdf.cell(usable_w, 7, _pdf_safe("Sin registros en el periodo seleccionado."), border=1)
            pdf.ln()
        else:
            for fila in filas:
                for val in fila:
                    texto = f"{val:.2f}" if isinstance(val, float) else str(val)
                    pdf.cell(col_w, 6.5, _pdf_safe(texto[:28]), border=1)
                pdf.ln()

    return bytes(pdf.output())
