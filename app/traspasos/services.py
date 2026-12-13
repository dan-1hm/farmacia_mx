from datetime import date

from app.db import execute, query_one, transaction
from app.inventario.services import generar_folio
from app.utils.auditoria import registrar_bitacora

CONTROLES_CONTROLADOS = ("CONTROLADO_G1", "CONTROLADO_G2", "CONTROLADO_G3")


class TraspasoError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _puede_operar_sucursal(usuario: dict, sucursal_activa_id: int, sucursal_objetivo_id: int) -> bool:
    if usuario is None or sucursal_activa_id != sucursal_objetivo_id:
        return False
    if usuario.get("acceso_todas_sucursales"):
        return True
    return usuario.get("sucursal_id") == sucursal_objetivo_id


def _saldo_producto_sucursal(conn, sucursal_id: int, producto_id: int) -> int:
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


def _validar_farmaceutico_sucursal(usuario_id: int, sucursal_id: int) -> bool:
    row = query_one(
        """
        SELECT u.id
        FROM usuarios u
        INNER JOIN roles r ON r.id = u.rol_id
        WHERE u.id = %s
          AND u.sucursal_id = %s
          AND r.clave = 'FARMACEUTICO'
          AND u.activo = 1
        LIMIT 1
        """,
        (usuario_id, sucursal_id),
    )
    return row is not None


def crear_traspaso(
    sucursal_activa_id: int,
    usuario: dict,
    es_solicitud: bool,
    otra_sucursal_id: int,
    partidas: list[dict],
    observaciones: str | None = None,
) -> dict:
    """
    Crea una solicitud de abastecimiento (es_solicitud=True, estado=SOLICITADO)
    o un envio directo desde la sucursal activa (es_solicitud=False, estado=APROBADO).
    """
    if not partidas:
        raise TraspasoError("Agrega al menos una partida al traspaso.")

    try:
        otra_id = int(otra_sucursal_id)
    except (TypeError, ValueError) as exc:
        raise TraspasoError("Selecciona una sucursal válida.") from exc

    if otra_id == sucursal_activa_id:
        raise TraspasoError("La sucursal origen y la sucursal destino deben ser distintas.")

    otra_suc = query_one(
        "SELECT id, clave, nombre FROM sucursales WHERE id = %s AND activa = 1 LIMIT 1",
        (otra_id,),
    )
    if otra_suc is None:
        raise TraspasoError("La sucursal seleccionada no existe o está inactiva.")

    if es_solicitud:
        sucursal_origen_id = otra_id
        sucursal_destino_id = sucursal_activa_id
        estado_inicial = "SOLICITADO"
        aprobado_por_id = None
    else:
        sucursal_origen_id = sucursal_activa_id
        sucursal_destino_id = otra_id
        estado_inicial = "APROBADO"
        aprobado_por_id = usuario["id"]

    with transaction() as conn:
        partidas_validadas = []
        contiene_controlados = 0

        for idx, item in enumerate(partidas, start=1):
            try:
                cantidad = int(item.get("cantidad_solicitada", 0))
            except (TypeError, ValueError) as exc:
                raise TraspasoError(f"Cantidad inválida en la partida #{idx}.") from exc
            if cantidad <= 0:
                raise TraspasoError(f"La cantidad debe ser mayor a 0 en la partida #{idx}.")

            if es_solicitud:
                try:
                    prod_id = int(item["producto_id"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise TraspasoError(f"Producto inválido en la partida #{idx}.") from exc

                prod = query_one(
                    "SELECT id, nombre_comercial, control_sanitario, activo FROM productos WHERE id = %s LIMIT 1",
                    (prod_id,),
                )
                if prod is None or not prod["activo"]:
                    raise TraspasoError(f"El producto de la partida #{idx} no existe o está inactivo.")

                if prod["control_sanitario"] in CONTROLES_CONTROLADOS:
                    contiene_controlados = 1

                partidas_validadas.append(
                    {
                        "producto_id": prod["id"],
                        "lote_origen_id": None,
                        "cantidad_solicitada": cantidad,
                        "costo_unitario": None,
                        "fecha_caducidad": None,
                    }
                )
            else:
                try:
                    lote_id = int(item["lote_origen_id"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise TraspasoError(f"Lote origen inválido en la partida #{idx}.") from exc

                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT l.id, l.sucursal_id, l.producto_id, l.numero_lote,
                               l.fecha_caducidad, l.cantidad_actual, l.costo_unitario,
                               l.activo, p.nombre_comercial, p.control_sanitario
                        FROM lotes l
                        INNER JOIN productos p ON p.id = l.producto_id
                        WHERE l.id = %s
                        FOR UPDATE
                        """,
                        (lote_id,),
                    )
                    lote = cursor.fetchone()

                if lote is None or not lote["activo"]:
                    raise TraspasoError(f"El lote de la partida #{idx} no existe o está inactivo.")
                if lote["sucursal_id"] != sucursal_origen_id:
                    raise TraspasoError(
                        "No puedes seleccionar lotes de otra sucursal.", status_code=403
                    )
                if lote["fecha_caducidad"] < date.today():
                    raise TraspasoError(
                        f"El lote {lote['numero_lote']} está caducado y no puede traspasarse."
                    )
                if int(lote["cantidad_actual"]) < cantidad:
                    raise TraspasoError(
                        f"Stock insuficiente en el lote {lote['numero_lote']} "
                        f"(disponible: {lote['cantidad_actual']}, solicitado: {cantidad})."
                    )

                if lote["control_sanitario"] in CONTROLES_CONTROLADOS:
                    contiene_controlados = 1

                partidas_validadas.append(
                    {
                        "producto_id": lote["producto_id"],
                        "lote_origen_id": lote["id"],
                        "cantidad_solicitada": cantidad,
                        "costo_unitario": lote["costo_unitario"],
                        "fecha_caducidad": lote["fecha_caducidad"],
                    }
                )

        folio = generar_folio(sucursal_activa_id, "TRASPASO", conn=conn)
        traspaso_id = execute(
            """
            INSERT INTO traspasos (
                folio,
                sucursal_origen_id,
                sucursal_destino_id,
                estado,
                es_solicitud,
                contiene_controlados,
                creado_por_id,
                aprobado_por_id,
                observaciones
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                folio,
                sucursal_origen_id,
                sucursal_destino_id,
                estado_inicial,
                1 if es_solicitud else 0,
                contiene_controlados,
                usuario["id"],
                aprobado_por_id,
                (observaciones or "").strip() or None,
            ),
            commit=False,
        )

        for p in partidas_validadas:
            execute(
                """
                INSERT INTO traspasos_detalle (
                    traspaso_id,
                    producto_id,
                    lote_origen_id,
                    cantidad_solicitada,
                    costo_unitario,
                    fecha_caducidad
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    traspaso_id,
                    p["producto_id"],
                    p["lote_origen_id"],
                    p["cantidad_solicitada"],
                    p["costo_unitario"],
                    p["fecha_caducidad"],
                ),
                commit=False,
            )

        registrar_bitacora(
            modulo="TRASPASOS",
            accion="CREAR_SOLICITUD_TRASPASO" if es_solicitud else "CREAR_TRASPASO",
            entidad="traspasos",
            entidad_id=traspaso_id,
            detalle=(
                f"Traspaso {folio} ({estado_inicial}) origen={sucursal_origen_id} -> "
                f"destino={sucursal_destino_id}, controlados={'SI' if contiene_controlados else 'NO'}"
            ),
            sucursal_id=sucursal_activa_id,
            usuario_id=usuario["id"],
            commit=False,
        )

    return {
        "traspaso_id": traspaso_id,
        "folio": folio,
        "estado": estado_inicial,
        "contiene_controlados": bool(contiene_controlados),
    }


def aprobar_traspaso(traspaso_id: int, sucursal_activa_id: int, usuario: dict) -> dict:
    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, folio, sucursal_origen_id, estado FROM traspasos WHERE id = %s FOR UPDATE",
                (traspaso_id,),
            )
            traspaso = cursor.fetchone()

        if traspaso is None:
            raise TraspasoError("Traspaso no encontrado.", status_code=404)

        if not _puede_operar_sucursal(usuario, sucursal_activa_id, traspaso["sucursal_origen_id"]):
            raise TraspasoError(
                "Solo la sucursal origen puede aprobar esta solicitud de traspaso.",
                status_code=403,
            )

        if traspaso["estado"] != "SOLICITADO":
            raise TraspasoError("Solo los traspasos en estado SOLICITADO pueden aprobarse.")

        execute(
            "UPDATE traspasos SET estado = 'APROBADO', aprobado_por_id = %s WHERE id = %s",
            (usuario["id"], traspaso_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="TRASPASOS",
            accion="APROBAR_TRASPASO",
            entidad="traspasos",
            entidad_id=traspaso_id,
            detalle=f"Solicitud de traspaso {traspaso['folio']} aprobada por {usuario['username']}",
            sucursal_id=traspaso["sucursal_origen_id"],
            usuario_id=usuario["id"],
            commit=False,
        )

    return {"traspaso_id": traspaso_id, "folio": traspaso["folio"], "estado": "APROBADO"}


def autorizar_controlado(
    traspaso_id: int, sucursal_activa_id: int, usuario: dict, lado: str
) -> dict:
    lado = (lado or "").strip().lower()
    if lado not in ("origen", "destino"):
        raise TraspasoError("Tipo de autorización inválido (usa origen o destino).")

    if usuario.get("rol_clave") != "FARMACEUTICO":
        raise TraspasoError(
            "Únicamente un usuario con rol FARMACEUTICO puede autorizar traspasos con medicamentos controlados.",
            status_code=403,
        )

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, folio, sucursal_origen_id, sucursal_destino_id,
                       estado, contiene_controlados
                FROM traspasos
                WHERE id = %s
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            traspaso = cursor.fetchone()

        if traspaso is None:
            raise TraspasoError("Traspaso no encontrado.", status_code=404)

        if not traspaso["contiene_controlados"]:
            raise TraspasoError("Este traspaso no contiene medicamentos controlados.")

        if lado == "origen":
            if (
                usuario.get("sucursal_id") != traspaso["sucursal_origen_id"]
                or sucursal_activa_id != traspaso["sucursal_origen_id"]
            ):
                raise TraspasoError(
                    "Solo el Farmacéutico de la sucursal origen puede autorizar la salida.",
                    status_code=403,
                )
            if traspaso["estado"] not in ("SOLICITADO", "APROBADO"):
                raise TraspasoError(
                    "La autorización de origen solo aplica antes de despachar el traspaso."
                )

            execute(
                "UPDATE traspasos SET autorizacion_farm_origen_id = %s WHERE id = %s",
                (usuario["id"], traspaso_id),
                commit=False,
            )
            registrar_bitacora(
                modulo="TRASPASOS",
                accion="AUTORIZAR_CONTROLADO_ORIGEN",
                entidad="traspasos",
                entidad_id=traspaso_id,
                detalle=f"Autorización sanitaria de origen en {traspaso['folio']} por {usuario['username']}",
                sucursal_id=traspaso["sucursal_origen_id"],
                usuario_id=usuario["id"],
                commit=False,
            )
        else:
            if (
                usuario.get("sucursal_id") != traspaso["sucursal_destino_id"]
                or sucursal_activa_id != traspaso["sucursal_destino_id"]
            ):
                raise TraspasoError(
                    "Solo el Farmacéutico de la sucursal destino puede autorizar la recepción.",
                    status_code=403,
                )
            if traspaso["estado"] != "EN_TRANSITO":
                raise TraspasoError(
                    "La autorización de destino aplica cuando el traspaso está EN_TRANSITO."
                )

            execute(
                "UPDATE traspasos SET autorizacion_farm_destino_id = %s WHERE id = %s",
                (usuario["id"], traspaso_id),
                commit=False,
            )
            registrar_bitacora(
                modulo="TRASPASOS",
                accion="AUTORIZAR_CONTROLADO_DESTINO",
                entidad="traspasos",
                entidad_id=traspaso_id,
                detalle=f"Autorización sanitaria de destino en {traspaso['folio']} por {usuario['username']}",
                sucursal_id=traspaso["sucursal_destino_id"],
                usuario_id=usuario["id"],
                commit=False,
            )

    return {"traspaso_id": traspaso_id, "folio": traspaso["folio"], "lado": lado}


def enviar_traspaso(
    traspaso_id: int,
    sucursal_activa_id: int,
    usuario: dict,
    asignaciones: dict[int, dict] | None = None,
) -> dict:
    """
    Despacha el traspaso (estado -> EN_TRANSITO), descuenta lotes en sucursal origen,
    registra SALIDA_TRASPASO en movimientos_inventario y en libro_controlados si aplica.
    """
    asignaciones = asignaciones or {}

    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, folio, sucursal_origen_id, sucursal_destino_id,
                       estado, contiene_controlados, autorizacion_farm_origen_id
                FROM traspasos
                WHERE id = %s
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            traspaso = cursor.fetchone()

        if traspaso is None:
            raise TraspasoError("Traspaso no encontrado.", status_code=404)

        if not _puede_operar_sucursal(usuario, sucursal_activa_id, traspaso["sucursal_origen_id"]):
            raise TraspasoError(
                "Solo la sucursal origen puede despachar este traspaso.", status_code=403
            )

        if traspaso["estado"] != "APROBADO":
            raise TraspasoError("Solo los traspasos en estado APROBADO pueden despacharse.")

        if traspaso["contiene_controlados"]:
            farm_orig_id = traspaso["autorizacion_farm_origen_id"]
            if not farm_orig_id or not _validar_farmaceutico_sucursal(
                farm_orig_id, traspaso["sucursal_origen_id"]
            ):
                raise TraspasoError(
                    "Envío bloqueado: este traspaso contiene medicamentos controlados y requiere "
                    "autorización del Farmacéutico de la sucursal origen.",
                    status_code=403,
                )

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT td.id, td.producto_id, td.lote_origen_id, td.cantidad_solicitada,
                       p.nombre_comercial, p.control_sanitario
                FROM traspasos_detalle td
                INNER JOIN productos p ON p.id = td.producto_id
                WHERE td.traspaso_id = %s
                ORDER BY td.id ASC
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            detalles = cursor.fetchall()

        if not detalles:
            raise TraspasoError("El traspaso no contiene partidas.")

        for det in detalles:
            asig = asignaciones.get(det["id"], {})
            lote_id_raw = asig.get("lote_origen_id") or det["lote_origen_id"]
            cant_raw = asig.get("cantidad_enviada") or det["cantidad_solicitada"]

            try:
                lote_id = int(lote_id_raw)
                cant_env = int(cant_raw)
                if cant_env <= 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise TraspasoError(
                    f"Asigna un lote vigente y cantidad válida para '{det['nombre_comercial']}'."
                ) from exc

            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, sucursal_id, producto_id, numero_lote,
                           fecha_caducidad, cantidad_actual, costo_unitario, activo
                    FROM lotes
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (lote_id,),
                )
                lote = cursor.fetchone()

            if lote is None or not lote["activo"]:
                raise TraspasoError(f"El lote seleccionado para '{det['nombre_comercial']}' no existe.")
            if lote["sucursal_id"] != traspaso["sucursal_origen_id"]:
                raise TraspasoError("El lote seleccionado no pertenece a la sucursal origen.", status_code=403)
            if lote["producto_id"] != det["producto_id"]:
                raise TraspasoError(f"El lote {lote['numero_lote']} no corresponde a '{det['nombre_comercial']}'.")
            if lote["fecha_caducidad"] < date.today():
                raise TraspasoError(
                    f"El lote {lote['numero_lote']} está caducado y no puede despacharse."
                )

            stock_ant = int(lote["cantidad_actual"])
            if stock_ant < cant_env:
                raise TraspasoError(
                    f"Stock insuficiente en lote {lote['numero_lote']} "
                    f"(disponible: {stock_ant}, a enviar: {cant_env})."
                )

            stock_nvo = stock_ant - cant_env
            execute(
                "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                (stock_nvo, lote["id"]),
                commit=False,
            )

            execute(
                """
                UPDATE traspasos_detalle
                SET
                    lote_origen_id = %s,
                    cantidad_enviada = %s,
                    costo_unitario = %s,
                    fecha_caducidad = %s
                WHERE id = %s
                """,
                (
                    lote["id"],
                    cant_env,
                    lote["costo_unitario"],
                    lote["fecha_caducidad"],
                    det["id"],
                ),
                commit=False,
            )

            execute(
                """
                INSERT INTO movimientos_inventario (
                    sucursal_id, lote_id, producto_id, tipo, cantidad,
                    stock_anterior, stock_nuevo, costo_unitario,
                    referencia_tipo, referencia_id, motivo, usuario_id
                ) VALUES (%s, %s, %s, 'SALIDA_TRASPASO', %s, %s, %s, %s, 'TRASPASO', %s, %s, %s)
                """,
                (
                    traspaso["sucursal_origen_id"],
                    lote["id"],
                    det["producto_id"],
                    cant_env,
                    stock_ant,
                    stock_nvo,
                    lote["costo_unitario"],
                    traspaso_id,
                    f"Envío traspaso {traspaso['folio']} hacia sucursal #{traspaso['sucursal_destino_id']}",
                    usuario["id"],
                ),
                commit=False,
            )

            if det["control_sanitario"] in CONTROLES_CONTROLADOS:
                saldo_res = _saldo_producto_sucursal(
                    conn, traspaso["sucursal_origen_id"], det["producto_id"]
                )
                saldo_ant = saldo_res + cant_env
                execute(
                    """
                    INSERT INTO libro_controlados (
                        sucursal_id, producto_id, lote_id, tipo_movimiento,
                        cantidad, saldo_anterior, saldo_resultante, traspaso_id,
                        responsable_sanitario_id, observaciones
                    ) VALUES (%s, %s, %s, 'SALIDA_TRASPASO', %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        traspaso["sucursal_origen_id"],
                        det["producto_id"],
                        lote["id"],
                        cant_env,
                        saldo_ant,
                        saldo_res,
                        traspaso_id,
                        traspaso["autorizacion_farm_origen_id"],
                        f"Salida por traspaso {traspaso['folio']}",
                    ),
                    commit=False,
                )

        execute(
            """
            UPDATE traspasos
            SET estado = 'EN_TRANSITO', enviado_por_id = %s, fecha_envio = NOW()
            WHERE id = %s
            """,
            (usuario["id"], traspaso_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="TRASPASOS",
            accion="ENVIAR_TRASPASO",
            entidad="traspasos",
            entidad_id=traspaso_id,
            detalle=f"Traspaso {traspaso['folio']} despachado (EN_TRANSITO) por {usuario['username']}",
            sucursal_id=traspaso["sucursal_origen_id"],
            usuario_id=usuario["id"],
            commit=False,
        )

    return {"traspaso_id": traspaso_id, "folio": traspaso["folio"], "estado": "EN_TRANSITO"}


def recibir_traspaso(
    traspaso_id: int,
    sucursal_activa_id: int,
    usuario: dict,
    recepciones: dict[int, dict],
) -> dict:
    """
    Confirma la recepcion del traspaso en sucursal destino (RECIBIDO o CON_DIFERENCIA),
    conservando exactamente numero_lote, fecha_caducidad y costo_unitario del lote origen.
    """
    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, folio, sucursal_origen_id, sucursal_destino_id,
                       estado, contiene_controlados, autorizacion_farm_destino_id
                FROM traspasos
                WHERE id = %s
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            traspaso = cursor.fetchone()

        if traspaso is None:
            raise TraspasoError("Traspaso no encontrado.", status_code=404)

        if not _puede_operar_sucursal(usuario, sucursal_activa_id, traspaso["sucursal_destino_id"]):
            raise TraspasoError(
                "Solo la sucursal destino puede confirmar la recepción de este traspaso.",
                status_code=403,
            )

        if traspaso["estado"] != "EN_TRANSITO":
            raise TraspasoError("Solo los traspasos EN_TRANSITO pueden recibirse.")

        if traspaso["contiene_controlados"]:
            farm_dest_id = traspaso["autorizacion_farm_destino_id"]
            if not farm_dest_id or not _validar_farmaceutico_sucursal(
                farm_dest_id, traspaso["sucursal_destino_id"]
            ):
                raise TraspasoError(
                    "Recepción bloqueada: este traspaso contiene medicamentos controlados y requiere "
                    "autorización del Farmacéutico de la sucursal destino.",
                    status_code=403,
                )

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    td.id, td.producto_id, td.lote_origen_id, td.cantidad_enviada,
                    td.costo_unitario, td.fecha_caducidad,
                    l_orig.numero_lote AS numero_lote_origen,
                    p.nombre_comercial, p.control_sanitario
                FROM traspasos_detalle td
                INNER JOIN lotes l_orig ON l_orig.id = td.lote_origen_id
                INNER JOIN productos p ON p.id = td.producto_id
                WHERE td.traspaso_id = %s
                ORDER BY td.id ASC
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            detalles = cursor.fetchall()

        hay_diferencia = False

        for det in detalles:
            rec = recepciones.get(det["id"])
            if rec is None:
                raise TraspasoError(
                    f"Captura la cantidad recibida para '{det['nombre_comercial']}'."
                )

            try:
                cant_rec = int(rec.get("cantidad_recibida"))
                if cant_rec < 0:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise TraspasoError(
                    f"Cantidad recibida inválida para '{det['nombre_comercial']}'."
                ) from exc

            motivo_dif = (rec.get("motivo_diferencia") or "").strip() or None
            cant_env = int(det["cantidad_enviada"])

            if cant_rec != cant_env:
                if not motivo_dif:
                    raise TraspasoError(
                        f"El motivo de diferencia es obligatorio para '{det['nombre_comercial']}' "
                        f"(enviadas: {cant_env}, recibidas: {cant_rec})."
                    )
                hay_diferencia = True

            lote_dest_id = None
            if cant_rec > 0:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT id, cantidad_actual
                        FROM lotes
                        WHERE sucursal_id = %s AND producto_id = %s AND numero_lote = %s
                        FOR UPDATE
                        """,
                        (
                            traspaso["sucursal_destino_id"],
                            det["producto_id"],
                            det["numero_lote_origen"],
                        ),
                    )
                    lote_dest = cursor.fetchone()

                if lote_dest is not None:
                    lote_dest_id = lote_dest["id"]
                    stock_ant = int(lote_dest["cantidad_actual"])
                    stock_nvo = stock_ant + cant_rec
                    execute(
                        """
                        UPDATE lotes
                        SET
                            cantidad_inicial = cantidad_inicial + %s,
                            cantidad_actual = %s,
                            costo_unitario = %s,
                            fecha_caducidad = %s,
                            activo = 1
                        WHERE id = %s
                        """,
                        (
                            cant_rec,
                            stock_nvo,
                            det["costo_unitario"],
                            det["fecha_caducidad"],
                            lote_dest_id,
                        ),
                        commit=False,
                    )
                else:
                    stock_ant = 0
                    stock_nvo = cant_rec
                    lote_dest_id = execute(
                        """
                        INSERT INTO lotes (
                            sucursal_id, producto_id, numero_lote, fecha_caducidad,
                            cantidad_inicial, cantidad_actual, costo_unitario
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            traspaso["sucursal_destino_id"],
                            det["producto_id"],
                            det["numero_lote_origen"],
                            det["fecha_caducidad"],
                            cant_rec,
                            cant_rec,
                            det["costo_unitario"],
                        ),
                        commit=False,
                    )

                execute(
                    """
                    INSERT INTO movimientos_inventario (
                        sucursal_id, lote_id, producto_id, tipo, cantidad,
                        stock_anterior, stock_nuevo, costo_unitario,
                        referencia_tipo, referencia_id, motivo, usuario_id
                    ) VALUES (%s, %s, %s, 'ENTRADA_TRASPASO', %s, %s, %s, %s, 'TRASPASO', %s, %s, %s)
                    """,
                    (
                        traspaso["sucursal_destino_id"],
                        lote_dest_id,
                        det["producto_id"],
                        cant_rec,
                        stock_ant,
                        stock_nvo,
                        det["costo_unitario"],
                        traspaso_id,
                        f"Recepción traspaso {traspaso['folio']}"
                        + (f" (Dif.: {motivo_dif})" if motivo_dif else ""),
                        usuario["id"],
                    ),
                    commit=False,
                )

                if det["control_sanitario"] in CONTROLES_CONTROLADOS:
                    saldo_res = _saldo_producto_sucursal(
                        conn, traspaso["sucursal_destino_id"], det["producto_id"]
                    )
                    saldo_ant = max(0, saldo_res - cant_rec)
                    execute(
                        """
                        INSERT INTO libro_controlados (
                            sucursal_id, producto_id, lote_id, tipo_movimiento,
                            cantidad, saldo_anterior, saldo_resultante, traspaso_id,
                            responsable_sanitario_id, observaciones
                        ) VALUES (%s, %s, %s, 'ENTRADA_TRASPASO', %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            traspaso["sucursal_destino_id"],
                            det["producto_id"],
                            lote_dest_id,
                            cant_rec,
                            saldo_ant,
                            saldo_res,
                            traspaso_id,
                            traspaso["autorizacion_farm_destino_id"],
                            f"Entrada por traspaso {traspaso['folio']}",
                        ),
                        commit=False,
                    )

            execute(
                """
                UPDATE traspasos_detalle
                SET lote_destino_id = %s, cantidad_recibida = %s, motivo_diferencia = %s
                WHERE id = %s
                """,
                (lote_dest_id, cant_rec, motivo_dif, det["id"]),
                commit=False,
            )

        nuevo_estado = "CON_DIFERENCIA" if hay_diferencia else "RECIBIDO"
        execute(
            """
            UPDATE traspasos
            SET estado = %s, recibido_por_id = %s, fecha_recepcion = NOW()
            WHERE id = %s
            """,
            (nuevo_estado, usuario["id"], traspaso_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="TRASPASOS",
            accion="RECIBIR_TRASPASO" if nuevo_estado == "RECIBIDO" else "RECIBIR_TRASPASO_DIFERENCIA",
            entidad="traspasos",
            entidad_id=traspaso_id,
            detalle=f"Traspaso {traspaso['folio']} recibido con estado {nuevo_estado} por {usuario['username']}",
            sucursal_id=traspaso["sucursal_destino_id"],
            usuario_id=usuario["id"],
            commit=False,
        )

    return {"traspaso_id": traspaso_id, "folio": traspaso["folio"], "estado": nuevo_estado}


def cancelar_traspaso(
    traspaso_id: int, sucursal_activa_id: int, usuario: dict, motivo: str | None = None
) -> dict:
    with transaction() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, folio, sucursal_origen_id, sucursal_destino_id, estado, observaciones
                FROM traspasos
                WHERE id = %s
                FOR UPDATE
                """,
                (traspaso_id,),
            )
            traspaso = cursor.fetchone()

        if traspaso is None:
            raise TraspasoError("Traspaso no encontrado.", status_code=404)

        puede = (
            usuario.get("acceso_todas_sucursales")
            or _puede_operar_sucursal(usuario, sucursal_activa_id, traspaso["sucursal_origen_id"])
            or _puede_operar_sucursal(usuario, sucursal_activa_id, traspaso["sucursal_destino_id"])
        )
        if not puede:
            raise TraspasoError("No tienes permiso para cancelar este traspaso.", status_code=403)

        if traspaso["estado"] not in ("SOLICITADO", "APROBADO"):
            raise TraspasoError(
                "Solo pueden cancelarse traspasos en estado SOLICITADO o APROBADO."
            )

        motivo_txt = (motivo or "").strip()
        obs_nueva = traspaso["observaciones"] or ""
        if motivo_txt:
            obs_nueva = f"{obs_nueva} | Cancelado: {motivo_txt}".strip(" |")[:255]

        execute(
            "UPDATE traspasos SET estado = 'CANCELADO', observaciones = %s WHERE id = %s",
            (obs_nueva or None, traspaso_id),
            commit=False,
        )

        registrar_bitacora(
            modulo="TRASPASOS",
            accion="CANCELAR_TRASPASO",
            entidad="traspasos",
            entidad_id=traspaso_id,
            detalle=f"Traspaso {traspaso['folio']} cancelado. {motivo_txt}".strip(),
            sucursal_id=sucursal_activa_id,
            usuario_id=usuario["id"],
            commit=False,
        )

    return {"traspaso_id": traspaso_id, "folio": traspaso["folio"], "estado": "CANCELADO"}
