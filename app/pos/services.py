from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.db import execute, query_all, query_one, transaction
from app.inventario.services import descontar_fefo, generar_folio
from app.utils.auditoria import registrar_bitacora

Q2 = Decimal("0.01")

ROLES_DESCUENTO = ("DUENO", "ADMIN_GENERAL", "GERENTE")
ROLES_CANCELACION = ("DUENO", "ADMIN_GENERAL", "GERENTE")
FORMAS_PAGO_VALIDAS = ("EFECTIVO", "TARJETA", "TRANSFERENCIA", "CREDITO")
CONTROLES_CON_RECETA = (
    "RECETA",
    "RECETA_RETENIDA",
    "CONTROLADO_G1",
    "CONTROLADO_G2",
    "CONTROLADO_G3",
)
CONTROLES_RETENIDA = (
    "RECETA_RETENIDA",
    "CONTROLADO_G1",
    "CONTROLADO_G2",
    "CONTROLADO_G3",
)
CONTROLES_CONTROLADOS = ("CONTROLADO_G1", "CONTROLADO_G2", "CONTROLADO_G3")


class PosError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _to_decimal(valor, nombre_campo: str = "valor") -> Decimal:
    try:
        dec = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise PosError(f"Valor numérico inválido para {nombre_campo}.") from exc
    return dec.quantize(Q2, rounding=ROUND_HALF_UP)


def _distribuir_monto(monto: Decimal, pesos: list[Decimal]) -> list[Decimal]:
    """Distribuye un monto Decimal proporcionalmente a pesos conservando la suma exacta."""
    if not pesos or monto == Decimal("0.00"):
        return [Decimal("0.00") for _ in pesos]

    suma_pesos = sum(pesos, Decimal("0.00"))
    if suma_pesos <= Decimal("0.00"):
        return [Decimal("0.00") for _ in pesos]

    partes = [
        (monto * peso / suma_pesos).quantize(Q2, rounding=ROUND_HALF_UP)
        for peso in pesos
    ]
    diferencia = monto - sum(partes, Decimal("0.00"))
    if diferencia != Decimal("0.00"):
        idx_mayor = max(range(len(pesos)), key=lambda i: pesos[i])
        partes[idx_mayor] = (partes[idx_mayor] + diferencia).quantize(Q2, rounding=ROUND_HALF_UP)
    return partes


def calcular_totales_carrito(items: list[dict], descuento_global=0) -> dict:
    """
    Calcula por linea usando Decimal (redondeo a 2 decimales):
    subtotal bruto, descuento por linea + descuento global prorrateado,
    IVA exacto segun tasa_iva del producto (0% o 16%) y total final.
    """
    if not items:
        raise PosError("El carrito está vacío.")

    desc_global = _to_decimal(descuento_global or 0, "descuento_global")
    if desc_global < Decimal("0.00"):
        raise PosError("El descuento global no puede ser negativo.")

    preliminares = []
    for idx, item in enumerate(items, start=1):
        try:
            cantidad = int(item["cantidad"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PosError(f"Cantidad inválida en la línea {idx}.") from exc
        if cantidad <= 0:
            raise PosError(f"La cantidad debe ser mayor a 0 en la línea {idx}.")

        precio_unit = _to_decimal(item["precio_unitario"], f"precio_unitario (línea {idx})")
        if precio_unit < Decimal("0.00"):
            raise PosError(f"Precio unitario inválido en la línea {idx}.")

        tasa_iva = _to_decimal(item.get("tasa_iva", 0), f"tasa_iva (línea {idx})")
        if tasa_iva not in (Decimal("0.00"), Decimal("16.00")):
            raise PosError(f"Tasa de IVA no permitida en la línea {idx}: {tasa_iva}")

        desc_linea = _to_decimal(item.get("descuento_linea", 0), f"descuento_linea (línea {idx})")
        importe_bruto = (precio_unit * Decimal(cantidad)).quantize(Q2, rounding=ROUND_HALF_UP)
        if desc_linea < Decimal("0.00") or desc_linea > importe_bruto:
            raise PosError(f"Descuento inválido en la línea {idx}.")

        base_tras_linea = (importe_bruto - desc_linea).quantize(Q2, rounding=ROUND_HALF_UP)
        preliminares.append(
            {
                **item,
                "cantidad": cantidad,
                "precio_unitario": precio_unit,
                "tasa_iva": tasa_iva,
                "importe_bruto": importe_bruto,
                "desc_linea": desc_linea,
                "base_tras_linea": base_tras_linea,
            }
        )

    total_base_tras_linea = sum(
        (p["base_tras_linea"] for p in preliminares), Decimal("0.00")
    )
    if desc_global > total_base_tras_linea:
        raise PosError("El descuento global no puede superar el subtotal del carrito.")

    desc_global_por_linea = _distribuir_monto(
        desc_global, [p["base_tras_linea"] for p in preliminares]
    )

    lineas_calculadas = []
    subtotal = Decimal("0.00")
    descuento_total = Decimal("0.00")
    iva_total = Decimal("0.00")

    for p, desc_g in zip(preliminares, desc_global_por_linea):
        descuento_linea_total = (p["desc_linea"] + desc_g).quantize(Q2, rounding=ROUND_HALF_UP)
        base_imponible = (p["importe_bruto"] - descuento_linea_total).quantize(
            Q2, rounding=ROUND_HALF_UP
        )
        iva_linea = (base_imponible * p["tasa_iva"] / Decimal("100")).quantize(
            Q2, rounding=ROUND_HALF_UP
        )
        total_linea = (base_imponible + iva_linea).quantize(Q2, rounding=ROUND_HALF_UP)

        subtotal += p["importe_bruto"]
        descuento_total += descuento_linea_total
        iva_total += iva_linea

        lineas_calculadas.append(
            {
                **p,
                "descuento_linea": descuento_linea_total,
                "base_imponible": base_imponible,
                "iva_linea": iva_linea,
                "total_linea": total_linea,
            }
        )

    total = (subtotal - descuento_total + iva_total).quantize(Q2, rounding=ROUND_HALF_UP)

    return {
        "lineas": lineas_calculadas,
        "subtotal": subtotal.quantize(Q2, rounding=ROUND_HALF_UP),
        "descuento_total": descuento_total.quantize(Q2, rounding=ROUND_HALF_UP),
        "iva_total": iva_total.quantize(Q2, rounding=ROUND_HALF_UP),
        "total": total,
    }


def _validar_datos_receta(datos_receta: dict | None) -> dict:
    if not datos_receta:
        raise PosError(
            "Esta venta incluye medicamentos con receta. Captura los datos obligatorios de la receta médica."
        )

    campos = (
        ("folio_receta", "Folio de receta"),
        ("nombre_medico", "Nombre del médico"),
        ("cedula_profesional", "Cédula profesional"),
        ("institucion", "Institución"),
        ("fecha_emision", "Fecha de emisión"),
        ("nombre_paciente", "Nombre del paciente"),
    )
    limpios = {}
    faltantes = []
    for clave, etiqueta in campos:
        val = str(datos_receta.get(clave, "") or "").strip()
        if not val:
            faltantes.append(etiqueta)
        limpios[clave] = val

    if faltantes:
        raise PosError(
            "Faltan datos obligatorios de la receta médica: " + ", ".join(faltantes) + "."
        )

    try:
        fecha_emision = datetime.strptime(limpios["fecha_emision"], "%Y-%m-%d").date()
    except ValueError as exc:
        raise PosError("La fecha de emisión de la receta no tiene un formato válido (YYYY-MM-DD).") from exc

    if fecha_emision > date.today():
        raise PosError("La fecha de emisión de la receta no puede ser futura.")

    limpios["fecha_emision_date"] = fecha_emision
    return limpios


def _saldo_actual_producto_sucursal(conn, sucursal_id: int, producto_id: int) -> int:
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT COALESCE(SUM(cantidad_actual), 0) AS saldo
            FROM lotes
            WHERE sucursal_id = %s
              AND producto_id = %s
              AND activo = 1
              AND fecha_caducidad >= CURDATE()
            """,
            (sucursal_id, producto_id),
        )
        row = cursor.fetchone()
    return int(row["saldo"]) if row else 0


def procesar_venta(
    sucursal_id: int,
    turno_caja_id: int,
    usuario: dict,
    items_solicitados: list[dict],
    forma_pago: str,
    cliente_id=None,
    monto_recibido=None,
    descuento_global=Decimal("0.00"),
    datos_receta: dict | None = None,
) -> dict:
    """
    Procesa una venta completa dentro de una unica transaccion:
    - Valida turno abierto, permisos de descuento y reglas sanitarias/controlados.
    - Valida credito de cadena (FOR UPDATE) o efectivo/cambio.
    - Descuenta stock en orden FEFO bloqueando lotes caducados.
    - Registra ventas, ventas_detalle, recetas, libro_controlados, turno y bitacora.
    """
    if not items_solicitados:
        raise PosError("Agrega al menos un producto al carrito para cobrar.")

    forma_pago = (forma_pago or "").strip().upper()
    if forma_pago not in FORMAS_PAGO_VALIDAS:
        raise PosError("Forma de pago no válida.")

    desc_global_dec = _to_decimal(descuento_global or 0, "descuento_global")
    if desc_global_dec < Decimal("0.00"):
        raise PosError("El descuento global no puede ser negativo.")

    puede_descuento = usuario.get("rol_clave") in ROLES_DESCUENTO
    if desc_global_dec > Decimal("0.00") and not puede_descuento:
        raise PosError(
            "Tu rol no tiene permiso para aplicar descuentos.", status_code=403
        )

    # Validar y agrupar items por producto
    items_preparados = []
    for idx, raw in enumerate(items_solicitados, start=1):
        try:
            prod_id = int(raw["producto_id"])
            cantidad = int(raw["cantidad"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PosError(f"Producto o cantidad inválida en la línea {idx}.") from exc
        if cantidad <= 0:
            raise PosError(f"La cantidad debe ser mayor a 0 en la línea {idx}.")

        desc_linea = _to_decimal(raw.get("descuento_linea", 0), f"descuento_linea (línea {idx})")
        if desc_linea > Decimal("0.00") and not puede_descuento:
            raise PosError(
                "Tu rol no tiene permiso para aplicar descuentos.", status_code=403
            )

        items_preparados.append(
            {
                "producto_id": prod_id,
                "cantidad": cantidad,
                "descuento_linea": desc_linea,
            }
        )

    with transaction() as conn:
        # 1. Validar turno de caja abierto en la sucursal activa
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, sucursal_id, caja_id, folio, estado
                FROM turnos_caja
                WHERE id = %s
                FOR UPDATE
                """,
                (turno_caja_id,),
            )
            turno = cursor.fetchone()

        if turno is None or turno["sucursal_id"] != sucursal_id or turno["estado"] != "ABIERTO":
            raise PosError(
                "Debes tener un turno de caja abierto en la sucursal activa para registrar ventas."
            )

        # 2. Consultar productos y precios vigentes de la sucursal en servidor
        items_enriquecidos = []
        requiere_receta = False
        es_retenida = False
        tiene_controlados = False

        for item in items_preparados:
            prod = query_one(
                """
                SELECT
                    p.id,
                    p.codigo_barras,
                    p.nombre_comercial,
                    p.control_sanitario,
                    p.tasa_iva,
                    p.activo,
                    COALESCE(ps.precio_venta, p.precio_venta_base) AS precio_venta_vigente
                FROM productos p
                LEFT JOIN precios_sucursal ps
                    ON ps.producto_id = p.id AND ps.sucursal_id = %s AND ps.activo = 1
                WHERE p.id = %s
                LIMIT 1
                """,
                (sucursal_id, item["producto_id"]),
            )
            if prod is None or not prod["activo"]:
                raise PosError(f"El producto ID {item['producto_id']} no existe o está inactivo.")

            control = prod["control_sanitario"]
            if control in CONTROLES_CON_RECETA:
                requiere_receta = True
            if control in CONTROLES_RETENIDA:
                es_retenida = True
            if control in CONTROLES_CONTROLADOS:
                tiene_controlados = True

            items_enriquecidos.append(
                {
                    "producto_id": prod["id"],
                    "nombre_comercial": prod["nombre_comercial"],
                    "control_sanitario": control,
                    "cantidad": item["cantidad"],
                    "precio_unitario": prod["precio_venta_vigente"],
                    "tasa_iva": prod["tasa_iva"],
                    "descuento_linea": item["descuento_linea"],
                }
            )

        # 3. Validar reglas sanitarias y rol para medicamentos controlados
        if tiene_controlados and usuario.get("rol_clave") != "FARMACEUTICO":
            raise PosError(
                "Venta bloqueada: únicamente un usuario con rol FARMACEUTICO puede vender medicamentos controlados.",
                status_code=403,
            )

        receta_limpia = _validar_datos_receta(datos_receta) if requiere_receta else None

        # 4. Calcular totales exactos con Decimal
        calculo = calcular_totales_carrito(items_enriquecidos, descuento_global=desc_global_dec)
        subtotal = calculo["subtotal"]
        descuento_total = calculo["descuento_total"]
        iva_total = calculo["iva_total"]
        total = calculo["total"]

        # 5. Validar forma de pago (CREDITO / EFECTIVO)
        cliente_id_int = None
        if cliente_id not in (None, "", "0"):
            try:
                cliente_id_int = int(cliente_id)
            except (TypeError, ValueError) as exc:
                raise PosError("Cliente inválido.") from exc

        fecha_vencimiento_credito = None
        monto_recibido_dec = None
        cambio_dec = None

        if forma_pago == "CREDITO":
            if cliente_id_int is None:
                raise PosError("Selecciona un cliente autorizado para ventas a crédito.")

            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, nombre_completo, activo, credito_activo,
                           limite_credito, saldo_actual, dias_credito
                    FROM clientes
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (cliente_id_int,),
                )
                cliente = cursor.fetchone()

            if cliente is None or not cliente["activo"]:
                raise PosError("El cliente seleccionado no existe o está inactivo.")
            if not cliente["credito_activo"]:
                raise PosError(
                    f"El cliente {cliente['nombre_completo']} no tiene crédito autorizado."
                )

            nuevo_saldo = (cliente["saldo_actual"] + total).quantize(Q2, rounding=ROUND_HALF_UP)
            if nuevo_saldo > cliente["limite_credito"]:
                disponible = (cliente["limite_credito"] - cliente["saldo_actual"]).quantize(
                    Q2, rounding=ROUND_HALF_UP
                )
                raise PosError(
                    f"Límite de crédito excedido para {cliente['nombre_completo']}. "
                    f"Crédito disponible: ${disponible:.2f}, total de venta: ${total:.2f}."
                )

            dias_cred = int(cliente["dias_credito"] or 15)
            fecha_vencimiento_credito = date.today() + timedelta(days=dias_cred)
            execute(
                "UPDATE clientes SET saldo_actual = %s WHERE id = %s",
                (nuevo_saldo, cliente_id_int),
                commit=False,
            )
        elif forma_pago == "EFECTIVO":
            if monto_recibido in (None, ""):
                raise PosError("Ingresa el monto recibido en efectivo.")
            monto_recibido_dec = _to_decimal(monto_recibido, "monto_recibido")
            if monto_recibido_dec < total:
                raise PosError(
                    f"El monto recibido (${monto_recibido_dec:.2f}) es menor al total (${total:.2f})."
                )
            cambio_dec = (monto_recibido_dec - total).quantize(Q2, rounding=ROUND_HALF_UP)
        else:
            monto_recibido_dec = total
            cambio_dec = Decimal("0.00")

        # 6. Generar folio independiente de sucursal e insertar cabecera de venta
        folio = generar_folio(sucursal_id, "VENTA", conn=conn)

        venta_id = execute(
            """
            INSERT INTO ventas (
                sucursal_id,
                turno_caja_id,
                folio,
                cliente_id,
                usuario_id,
                subtotal,
                descuento_total,
                iva_total,
                total,
                forma_pago,
                monto_recibido,
                cambio,
                fecha_vencimiento_credito,
                estado
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'COMPLETADA')
            """,
            (
                sucursal_id,
                turno_caja_id,
                folio,
                cliente_id_int,
                usuario["id"],
                subtotal,
                descuento_total,
                iva_total,
                total,
                forma_pago,
                monto_recibido_dec,
                cambio_dec,
                fecha_vencimiento_credito,
            ),
            commit=False,
        )

        # 7. Descontar inventario por FEFO e insertar ventas_detalle por cada lote consumido
        lotes_receta = []
        lotes_controlados = []

        for linea in calculo["lineas"]:
            afectados = descontar_fefo(
                sucursal_id=sucursal_id,
                producto_id=linea["producto_id"],
                cantidad=linea["cantidad"],
                tipo_movimiento="SALIDA_VENTA",
                usuario_id=usuario["id"],
                referencia_tipo="VENTA",
                referencia_id=venta_id,
                motivo=f"Venta {folio}",
            )

            pesos = [Decimal(a["cantidad"]) for a in afectados]
            descuentos_lote = _distribuir_monto(linea["descuento_linea"], pesos)
            ivas_lote = _distribuir_monto(linea["iva_linea"], pesos)

            for lote_info, desc_lote, iva_lote in zip(afectados, descuentos_lote, ivas_lote):
                bruto_lote = (linea["precio_unitario"] * Decimal(lote_info["cantidad"])).quantize(
                    Q2, rounding=ROUND_HALF_UP
                )
                subtotal_lote = (bruto_lote - desc_lote).quantize(Q2, rounding=ROUND_HALF_UP)

                execute(
                    """
                    INSERT INTO ventas_detalle (
                        venta_id,
                        producto_id,
                        lote_id,
                        cantidad,
                        precio_unitario,
                        descuento_linea,
                        tasa_iva,
                        iva_linea,
                        subtotal_linea,
                        costo_unitario
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        venta_id,
                        linea["producto_id"],
                        lote_info["lote_id"],
                        lote_info["cantidad"],
                        linea["precio_unitario"],
                        desc_lote,
                        linea["tasa_iva"],
                        iva_lote,
                        subtotal_lote,
                        lote_info["costo_unitario"],
                    ),
                    commit=False,
                )

                if linea["control_sanitario"] in CONTROLES_CON_RECETA:
                    lotes_receta.append(
                        {
                            "producto_id": linea["producto_id"],
                            "lote_id": lote_info["lote_id"],
                            "cantidad": lote_info["cantidad"],
                        }
                    )
                if linea["control_sanitario"] in CONTROLES_CONTROLADOS:
                    lotes_controlados.append(
                        {
                            "producto_id": linea["producto_id"],
                            "lote_id": lote_info["lote_id"],
                            "cantidad": lote_info["cantidad"],
                        }
                    )

        # 8. Insertar receta y recetas_detalle si corresponde
        receta_id = None
        if requiere_receta and receta_limpia is not None:
            receta_id = execute(
                """
                INSERT INTO recetas (
                    sucursal_id,
                    venta_id,
                    folio_receta,
                    nombre_medico,
                    cedula_profesional,
                    institucion,
                    fecha_emision,
                    nombre_paciente,
                    es_retenida,
                    estado,
                    usuario_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    sucursal_id,
                    venta_id,
                    receta_limpia["folio_receta"],
                    receta_limpia["nombre_medico"],
                    receta_limpia["cedula_profesional"],
                    receta_limpia["institucion"],
                    receta_limpia["fecha_emision_date"],
                    receta_limpia["nombre_paciente"],
                    1 if es_retenida else 0,
                    "RETENIDA" if es_retenida else "SURTIDA",
                    usuario["id"],
                ),
                commit=False,
            )

            for lr in lotes_receta:
                execute(
                    """
                    INSERT INTO recetas_detalle (receta_id, producto_id, lote_id, cantidad_surtida)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (receta_id, lr["producto_id"], lr["lote_id"], lr["cantidad"]),
                    commit=False,
                )

        # 9. Insertar salidas en libro_controlados
        if lotes_controlados:
            totales_por_producto: dict[int, int] = {}
            for lc in lotes_controlados:
                pid = lc["producto_id"]
                totales_por_producto[pid] = totales_por_producto.get(pid, 0) + lc["cantidad"]

            saldos_corridos: dict[int, int] = {}
            for pid, total_vendido_pid in totales_por_producto.items():
                saldo_final = _saldo_actual_producto_sucursal(conn, sucursal_id, pid)
                saldos_corridos[pid] = saldo_final + total_vendido_pid

            for lc in lotes_controlados:
                pid = lc["producto_id"]
                saldo_ant = saldos_corridos[pid]
                saldo_res = saldo_ant - lc["cantidad"]
                saldos_corridos[pid] = saldo_res

                execute(
                    """
                    INSERT INTO libro_controlados (
                        sucursal_id,
                        producto_id,
                        lote_id,
                        tipo_movimiento,
                        cantidad,
                        saldo_anterior,
                        saldo_resultante,
                        receta_id,
                        responsable_sanitario_id,
                        observaciones
                    ) VALUES (%s, %s, %s, 'SALIDA_VENTA', %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        sucursal_id,
                        pid,
                        lc["lote_id"],
                        lc["cantidad"],
                        saldo_ant,
                        saldo_res,
                        receta_id,
                        usuario["id"],
                        f"Venta {folio} (Receta {receta_limpia['folio_receta']})",
                    ),
                    commit=False,
                )

        # 10. Actualizar acumulados esperados del turno de caja
        columna_turno = {
            "EFECTIVO": "total_efectivo_esperado",
            "TARJETA": "total_tarjeta_esperado",
            "TRANSFERENCIA": "total_transferencia_esperado",
            "CREDITO": "total_credito_esperado",
        }[forma_pago]

        execute(
            f"UPDATE turnos_caja SET {columna_turno} = {columna_turno} + %s WHERE id = %s",
            (total, turno_caja_id),
            commit=False,
        )

        # 11. Registrar en bitacora de auditoria
        registrar_bitacora(
            modulo="POS",
            accion="VENTA_COMPLETADA",
            entidad="ventas",
            entidad_id=venta_id,
            detalle=(
                f"Venta {folio} por ${total:.2f} ({forma_pago})"
                + (f" con receta {receta_limpia['folio_receta']}" if receta_limpia else "")
            ),
            sucursal_id=sucursal_id,
            usuario_id=usuario["id"],
            commit=False,
        )

    return {
        "venta_id": venta_id,
        "folio": folio,
        "subtotal": subtotal,
        "descuento_total": descuento_total,
        "iva_total": iva_total,
        "total": total,
        "cambio": cambio_dec or Decimal("0.00"),
        "receta_id": receta_id,
    }


def cancelar_o_devolver_venta(
    venta_id: int,
    sucursal_id: int,
    usuario: dict,
    motivo: str,
    devoluciones: dict[int, int] | None = None,
) -> dict:
    """
    Cancelacion total o devolucion parcial de una venta (solo DUENO, ADMIN_GENERAL, GERENTE).
    Regresa las unidades exactamente al lote_id original, inserta ENTRADA_DEVOLUCION,
    ajusta credito/turno y registra en bitacora_auditoria.
    """
    if usuario.get("rol_clave") not in ROLES_CANCELACION:
        raise PosError(
            "Solo Dueño, Administrador General o Gerente pueden cancelar o devolver ventas.",
            status_code=403,
        )

    motivo_limpio = (motivo or "").strip()
    if not motivo_limpio:
        raise PosError("El motivo es obligatorio para cancelar o devolver una venta.")

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, sucursal_id, turno_caja_id, folio, cliente_id,
                       total, forma_pago, estado
                FROM ventas
                WHERE id = %s
                FOR UPDATE
                """,
                (venta_id,),
            )
            venta = cursor.fetchone()

        if venta is None:
            raise PosError("Venta no encontrada.", status_code=404)

        if venta["sucursal_id"] != sucursal_id:
            raise PosError("No tienes permiso para modificar ventas de otra sucursal.", status_code=403)

        if venta["estado"] == "CANCELADA":
            raise PosError("Esta venta ya fue cancelada previamente.")

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT vd.id, vd.producto_id, vd.lote_id, vd.cantidad,
                       vd.cantidad_devuelta, vd.subtotal_linea, vd.iva_linea,
                       vd.costo_unitario, p.control_sanitario
                FROM ventas_detalle vd
                INNER JOIN productos p ON p.id = vd.producto_id
                WHERE vd.venta_id = %s
                ORDER BY vd.id ASC
                FOR UPDATE
                """,
                (venta_id,),
            )
            detalles = cursor.fetchall()

        if not detalles:
            raise PosError("La venta no tiene líneas de detalle para devolver.")

        mapa_detalles = {d["id"]: d for d in detalles}
        cantidades_a_devolver: dict[int, int] = {}

        if devoluciones is None:
            for d in detalles:
                pendiente = int(d["cantidad"]) - int(d["cantidad_devuelta"])
                if pendiente > 0:
                    cantidades_a_devolver[d["id"]] = pendiente
        else:
            for det_id, qty in devoluciones.items():
                if det_id not in mapa_detalles:
                    raise PosError(f"La línea de venta #{det_id} no pertenece a esta venta.")
                try:
                    qty_int = int(qty)
                except (TypeError, ValueError) as exc:
                    raise PosError("Cantidad a devolver inválida.") from exc
                if qty_int < 0:
                    raise PosError("La cantidad a devolver no puede ser negativa.")
                if qty_int == 0:
                    continue
                d = mapa_detalles[det_id]
                pendiente = int(d["cantidad"]) - int(d["cantidad_devuelta"])
                if qty_int > pendiente:
                    raise PosError(
                        f"No puedes devolver {qty_int} unidades en la línea #{det_id}; "
                        f"solo quedan {pendiente} devolvibles."
                    )
                cantidades_a_devolver[det_id] = qty_int

        if not cantidades_a_devolver:
            raise PosError("Selecciona al menos una unidad para devolver.")

        monto_devuelto = Decimal("0.00")
        unidades_devueltas = 0

        for det_id, qty_dev in cantidades_a_devolver.items():
            d = mapa_detalles[det_id]
            unidades_devueltas += qty_dev

            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT id, cantidad_actual, costo_unitario FROM lotes WHERE id = %s FOR UPDATE",
                    (d["lote_id"],),
                )
                lote = cursor.fetchone()

            stock_anterior = int(lote["cantidad_actual"])
            stock_nuevo = stock_anterior + qty_dev

            execute(
                "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                (stock_nuevo, d["lote_id"]),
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
                ) VALUES (%s, %s, %s, 'ENTRADA_DEVOLUCION', %s, %s, %s, %s, 'DEVOLUCION_VENTA', %s, %s, %s)
                """,
                (
                    sucursal_id,
                    d["lote_id"],
                    d["producto_id"],
                    qty_dev,
                    stock_anterior,
                    stock_nuevo,
                    d["costo_unitario"],
                    venta_id,
                    f"Devolución venta {venta['folio']}: {motivo_limpio}",
                    usuario["id"],
                ),
                commit=False,
            )

            execute(
                "UPDATE ventas_detalle SET cantidad_devuelta = cantidad_devuelta + %s WHERE id = %s",
                (qty_dev, det_id),
                commit=False,
            )

            total_linea = (d["subtotal_linea"] + d["iva_linea"]).quantize(
                Q2, rounding=ROUND_HALF_UP
            )
            monto_linea_dev = (
                total_linea * Decimal(qty_dev) / Decimal(d["cantidad"])
            ).quantize(Q2, rounding=ROUND_HALF_UP)
            monto_devuelto = (monto_devuelto + monto_linea_dev).quantize(
                Q2, rounding=ROUND_HALF_UP
            )

            if d["control_sanitario"] in CONTROLES_CONTROLADOS:
                saldo_nuevo_prod = _saldo_actual_producto_sucursal(
                    conn, sucursal_id, d["producto_id"]
                )
                execute(
                    """
                    INSERT INTO libro_controlados (
                        sucursal_id,
                        producto_id,
                        lote_id,
                        tipo_movimiento,
                        cantidad,
                        saldo_anterior,
                        saldo_resultante,
                        responsable_sanitario_id,
                        observaciones
                    ) VALUES (%s, %s, %s, 'AJUSTE', %s, %s, %s, %s, %s)
                    """,
                    (
                        sucursal_id,
                        d["producto_id"],
                        d["lote_id"],
                        qty_dev,
                        max(0, saldo_nuevo_prod - qty_dev),
                        saldo_nuevo_prod,
                        usuario["id"],
                        f"Devolución venta {venta['folio']}: {motivo_limpio}",
                    ),
                    commit=False,
                )

        # Verificar si todas las lineas quedaron totalmente devueltas
        totalmente_devuelta = all(
            (int(d["cantidad_devuelta"]) + cantidades_a_devolver.get(d["id"], 0)) == int(d["cantidad"])
            for d in detalles
        )
        nuevo_estado = "CANCELADA" if totalmente_devuelta else "DEVOLUCION_PARCIAL"

        execute(
            """
            UPDATE ventas
            SET estado = %s, motivo_cancelacion = %s, autorizado_por_id = %s
            WHERE id = %s
            """,
            (nuevo_estado, motivo_limpio, usuario["id"], venta_id),
            commit=False,
        )

        if nuevo_estado == "CANCELADA":
            execute(
                "UPDATE recetas SET estado = 'CANCELADA' WHERE venta_id = %s",
                (venta_id,),
                commit=False,
            )

        # Ajustar saldo de credito si la venta fue a credito
        if venta["forma_pago"] == "CREDITO" and venta["cliente_id"] is not None:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT saldo_actual FROM clientes WHERE id = %s FOR UPDATE",
                    (venta["cliente_id"],),
                )
                cli = cursor.fetchone()
            if cli is not None:
                saldo_ajustado = max(
                    Decimal("0.00"),
                    (cli["saldo_actual"] - monto_devuelto).quantize(Q2, rounding=ROUND_HALF_UP),
                )
                execute(
                    "UPDATE clientes SET saldo_actual = %s WHERE id = %s",
                    (saldo_ajustado, venta["cliente_id"]),
                    commit=False,
                )

        # Ajustar acumulado del turno si sigue abierto
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, estado FROM turnos_caja WHERE id = %s FOR UPDATE",
                (venta["turno_caja_id"],),
            )
            turno = cursor.fetchone()

        if turno is not None and turno["estado"] == "ABIERTO":
            columna_turno = {
                "EFECTIVO": "total_efectivo_esperado",
                "TARJETA": "total_tarjeta_esperado",
                "TRANSFERENCIA": "total_transferencia_esperado",
                "CREDITO": "total_credito_esperado",
            }[venta["forma_pago"]]
            execute(
                f"UPDATE turnos_caja SET {columna_turno} = GREATEST(0.00, {columna_turno} - %s) WHERE id = %s",
                (monto_devuelto, venta["turno_caja_id"]),
                commit=False,
            )

        accion_bitacora = "CANCELAR_VENTA" if nuevo_estado == "CANCELADA" else "DEVOLUCION_PARCIAL_VENTA"
        registrar_bitacora(
            modulo="POS",
            accion=accion_bitacora,
            entidad="ventas",
            entidad_id=venta_id,
            detalle=(
                f"{nuevo_estado} en venta {venta['folio']}: {unidades_devueltas} uds devueltas "
                f"(${monto_devuelto:.2f}). Motivo: {motivo_limpio}"
            ),
            sucursal_id=sucursal_id,
            usuario_id=usuario["id"],
            commit=False,
        )

    return {
        "venta_id": venta_id,
        "folio": venta["folio"],
        "estado": nuevo_estado,
        "monto_devuelto": monto_devuelto,
        "unidades_devueltas": unidades_devueltas,
    }
