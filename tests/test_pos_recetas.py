import re
from decimal import Decimal
import pytest

from app import create_app
from app.db import execute, query_all, query_one
from app.pos.services import calcular_totales_carrito


def _extraer_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if match:
        return match.group(1)
    match_data = re.search(r'data-csrf-token="([^"]+)"', html)
    assert match_data is not None, "No se encontró csrf_token en el HTML."
    return match_data.group(1)


def _login(client, username: str, password: str = "Farmacia2026!"):
    resp_get = client.get("/login")
    assert resp_get.status_code == 200
    csrf_token = _extraer_csrf(resp_get.get_data(as_text=True))
    return client.post(
        "/login",
        data={
            "csrf_token": csrf_token,
            "username": username,
            "password": password,
        },
        follow_redirects=False,
    )


def _receta_valida():
    return {
        "folio_receta": "REC-TEST-2026-001",
        "nombre_medico": "Dr. Manuel Ortega Ruiz",
        "cedula_profesional": "7654321",
        "institucion": "Hospital General Toluca",
        "fecha_emision": "2026-12-12",
        "nombre_paciente": "Ana López Pérez",
    }


def _limpiar_venta(app, venta_id: int, turno_snapshot: dict, folio_venta_orig: int):
    with app.app_context():
        detalles = query_all(
            "SELECT lote_id, cantidad, cantidad_devuelta FROM ventas_detalle WHERE venta_id = %s",
            (venta_id,),
        )
        for d in detalles:
            neto_descontado = int(d["cantidad"]) - int(d["cantidad_devuelta"])
            if neto_descontado > 0:
                execute(
                    "UPDATE lotes SET cantidad_actual = cantidad_actual + %s WHERE id = %s",
                    (neto_descontado, d["lote_id"]),
                )

        execute("DELETE FROM libro_controlados WHERE receta_id IN (SELECT id FROM recetas WHERE venta_id = %s)", (venta_id,))
        execute("DELETE FROM libro_controlados WHERE observaciones LIKE %s", (f"%venta%",))
        execute("DELETE FROM recetas WHERE venta_id = %s", (venta_id,))
        execute(
            "DELETE FROM movimientos_inventario WHERE referencia_tipo IN ('VENTA', 'DEVOLUCION_VENTA') AND referencia_id = %s",
            (venta_id,),
        )
        execute("DELETE FROM bitacora_auditoria WHERE entidad = 'ventas' AND entidad_id = %s", (str(venta_id),))
        execute("DELETE FROM ventas WHERE id = %s", (venta_id,))
        execute(
            """
            UPDATE turnos_caja
            SET
                total_efectivo_esperado = %s,
                total_tarjeta_esperado = %s,
                total_transferencia_esperado = %s,
                total_credito_esperado = %s,
                total_retiros = %s
            WHERE id = %s
            """,
            (
                turno_snapshot["total_efectivo_esperado"],
                turno_snapshot["total_tarjeta_esperado"],
                turno_snapshot["total_transferencia_esperado"],
                turno_snapshot["total_credito_esperado"],
                turno_snapshot["total_retiros"],
                turno_snapshot["id"],
            ),
        )
        execute(
            "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'",
            (folio_venta_orig,),
        )


@pytest.fixture()
def app():
    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_1_iva_y_totales_carrito_mixto():
    # Medicamento IVA 0% ($79.00 x 2 = $158.00) + Insumo IVA 16% ($36.00 x 2 = $72.00, desc $12.00 -> base $60.00 -> IVA $9.60)
    res = calcular_totales_carrito(
        [
            {"precio_unitario": Decimal("79.00"), "cantidad": 2, "tasa_iva": Decimal("0.00"), "descuento_linea": Decimal("0.00")},
            {"precio_unitario": Decimal("36.00"), "cantidad": 2, "tasa_iva": Decimal("16.00"), "descuento_linea": Decimal("12.00")},
        ],
        descuento_global=Decimal("0.00"),
    )
    assert res["subtotal"] == Decimal("230.00")
    assert res["descuento_total"] == Decimal("12.00")
    assert res["iva_total"] == Decimal("9.60")
    assert res["total"] == Decimal("227.60")

    # Carrito mixto con descuento global prorrateado ($20 sobre $100 med 0% + $100 insumo 16% -> $10 c/u)
    res_global = calcular_totales_carrito(
        [
            {"precio_unitario": Decimal("100.00"), "cantidad": 1, "tasa_iva": Decimal("0.00")},
            {"precio_unitario": Decimal("100.00"), "cantidad": 1, "tasa_iva": Decimal("16.00")},
        ],
        descuento_global=Decimal("20.00"),
    )
    assert res_global["subtotal"] == Decimal("200.00")
    assert res_global["descuento_total"] == Decimal("20.00")
    assert res_global["iva_total"] == Decimal("14.40")
    assert res_global["total"] == Decimal("194.40")


def test_2_venta_fefo_y_folio_suc01(app, client):
    assert _login(client, "cajero1").status_code == 302
    csrf_token = _extraer_csrf(client.get("/pos").get_data(as_text=True))

    with app.app_context():
        turno_snap = query_one("SELECT * FROM turnos_caja WHERE id = 1")
        folio_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'"
        )["ultimo_numero"]

    # Verificar que cajero1 no puede aplicar descuentos en servidor
    resp_desc = client.post(
        "/pos/vender",
        json={
            "turno_caja_id": 1,
            "forma_pago": "EFECTIVO",
            "monto_recibido": "500.00",
            "descuento_global": "10.00",
            "items": [{"producto_id": 2, "cantidad": 1}],
        },
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp_desc.status_code == 403

    venta_id = None
    try:
        # Vender 15 unidades de Paracetamol GI 500 mg (producto_id=2, $29 c/u = $435)
        resp = client.post(
            "/pos/vender",
            json={
                "turno_caja_id": 1,
                "forma_pago": "EFECTIVO",
                "monto_recibido": "500.00",
                "items": [{"producto_id": 2, "cantidad": 15}],
            },
            headers={"X-CSRFToken": csrf_token},
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["folio"] == f"SUC01-{folio_orig + 1:06d}"
        assert data["total"] == 435.0
        assert data["cambio"] == 65.0
        venta_id = data["venta_id"]

        with app.app_context():
            detalles = query_all(
                """
                SELECT l.numero_lote, vd.cantidad
                FROM ventas_detalle vd
                INNER JOIN lotes l ON l.id = vd.lote_id
                WHERE vd.venta_id = %s
                ORDER BY vd.id ASC
                """,
                (venta_id,),
            )
            assert len(detalles) == 2
            assert detalles[0]["numero_lote"] == "L-FEFO-18D" and detalles[0]["cantidad"] == 12
            assert detalles[1]["numero_lote"] == "LSUC01-002-A" and detalles[1]["cantidad"] == 3

        # Verificar ticket imprimible
        resp_ticket = client.get(f"/pos/ticket/{venta_id}")
        assert resp_ticket.status_code == 200
        html_ticket = resp_ticket.get_data(as_text=True)
        assert data["folio"] in html_ticket
        assert "L-FEFO-18D" in html_ticket
    finally:
        if venta_id is not None:
            _limpiar_venta(app, venta_id, turno_snap, folio_orig)


def test_3_receta_retenida_antibiotico(app, client):
    assert _login(client, "cajero1").status_code == 302
    csrf_token = _extraer_csrf(client.get("/pos").get_data(as_text=True))

    with app.app_context():
        turno_snap = query_one("SELECT * FROM turnos_caja WHERE id = 1")
        folio_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'"
        )["ultimo_numero"]

    # Sin datos de receta debe fallar (producto_id=12: Amoxicilina GI 500 mg, RECETA_RETENIDA)
    resp_sin = client.post(
        "/pos/vender",
        json={
            "turno_caja_id": 1,
            "forma_pago": "EFECTIVO",
            "monto_recibido": "100.00",
            "items": [{"producto_id": 12, "cantidad": 1}],
        },
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp_sin.status_code == 400
    assert "receta" in resp_sin.get_json()["error"].lower()

    venta_id = None
    try:
        # Con datos completos debe guardar en recetas con es_retenida=1
        resp_con = client.post(
            "/pos/vender",
            json={
                "turno_caja_id": 1,
                "forma_pago": "EFECTIVO",
                "monto_recibido": "100.00",
                "items": [{"producto_id": 12, "cantidad": 1}],
                "receta": _receta_valida(),
            },
            headers={"X-CSRFToken": csrf_token},
        )
        assert resp_con.status_code == 200
        venta_id = resp_con.get_json()["venta_id"]

        with app.app_context():
            receta = query_one(
                "SELECT id, folio_receta, es_retenida, estado FROM recetas WHERE venta_id = %s",
                (venta_id,),
            )
            assert receta is not None
            assert receta["folio_receta"] == "REC-TEST-2026-001"
            assert receta["es_retenida"] == 1
            assert receta["estado"] == "RETENIDA"

            det_rec = query_all("SELECT * FROM recetas_detalle WHERE receta_id = %s", (receta["id"],))
            assert len(det_rec) == 1
    finally:
        if venta_id is not None:
            _limpiar_venta(app, venta_id, turno_snap, folio_orig)


def test_4_controlados_bloqueo_cajero_y_libro_farma1(app, client):
    # 1) cajero1 intenta vender Clonazepam GI 2 mg (producto_id=38, CONTROLADO_G2) -> bloqueado 403
    assert _login(client, "cajero1").status_code == 302
    csrf_cajero = _extraer_csrf(client.get("/pos").get_data(as_text=True))

    resp_block = client.post(
        "/pos/vender",
        json={
            "turno_caja_id": 1,
            "forma_pago": "EFECTIVO",
            "monto_recibido": "200.00",
            "items": [{"producto_id": 38, "cantidad": 1}],
            "receta": _receta_valida(),
        },
        headers={"X-CSRFToken": csrf_cajero},
    )
    assert resp_block.status_code == 403
    assert "FARMACEUTICO" in resp_block.get_json()["error"]

    # 2) farma1 vende Clonazepam GI 2 mg con receta -> exito y registro en libro_controlados
    client_farma = app.test_client()
    assert _login(client_farma, "farma1").status_code == 302
    csrf_farma = _extraer_csrf(client_farma.get("/pos").get_data(as_text=True))

    with app.app_context():
        turno_snap = query_one("SELECT * FROM turnos_caja WHERE id = 1")
        folio_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'"
        )["ultimo_numero"]
        farma_id = query_one("SELECT id FROM usuarios WHERE username = 'farma1'")["id"]

    venta_id = None
    try:
        resp_ok = client_farma.post(
            "/pos/vender",
            json={
                "turno_caja_id": 1,
                "forma_pago": "EFECTIVO",
                "monto_recibido": "300.00",
                "items": [{"producto_id": 38, "cantidad": 2}],
                "receta": _receta_valida(),
            },
            headers={"X-CSRFToken": csrf_farma},
        )
        assert resp_ok.status_code == 200
        venta_id = resp_ok.get_json()["venta_id"]

        with app.app_context():
            receta = query_one("SELECT id, es_retenida FROM recetas WHERE venta_id = %s", (venta_id,))
            assert receta is not None and receta["es_retenida"] == 1

            libro = query_one(
                """
                SELECT tipo_movimiento, cantidad, saldo_anterior, saldo_resultante, responsable_sanitario_id
                FROM libro_controlados
                WHERE receta_id = %s
                """,
                (receta["id"],),
            )
            assert libro is not None
            assert libro["tipo_movimiento"] == "SALIDA_VENTA"
            assert libro["cantidad"] == 2
            assert libro["saldo_anterior"] == 40
            assert libro["saldo_resultante"] == 38
            assert libro["responsable_sanitario_id"] == farma_id

        # Verificar pantalla y exportacion CSV de libro de controlados
        assert client_farma.get("/recetas/controlados").status_code == 200
        resp_csv = client_farma.get("/recetas/controlados/exportar-csv")
        assert resp_csv.status_code == 200
        assert "text/csv" in resp_csv.headers["Content-Type"]
        assert "Clonazepam GI 2 mg" in resp_csv.get_data(as_text=True)
    finally:
        if venta_id is not None:
            _limpiar_venta(app, venta_id, turno_snap, folio_orig)


def test_5_cancelacion_devolucion_regresa_mismo_lote(app, client):
    assert _login(client, "cajero1").status_code == 302
    csrf_cajero = _extraer_csrf(client.get("/pos").get_data(as_text=True))

    with app.app_context():
        turno_snap = query_one("SELECT * FROM turnos_caja WHERE id = 1")
        folio_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'"
        )["ultimo_numero"]
        lote_orig = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND producto_id = 3 LIMIT 1"
        )
        cant_inicial = lote_orig["cantidad_actual"]

    venta_id = None
    try:
        resp_v = client.post(
            "/pos/vender",
            json={
                "turno_caja_id": 1,
                "forma_pago": "TARJETA",
                "items": [{"producto_id": 3, "cantidad": 3}],
            },
            headers={"X-CSRFToken": csrf_cajero},
        )
        assert resp_v.status_code == 200
        venta_id = resp_v.get_json()["venta_id"]

        with app.app_context():
            tras_venta = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_orig["id"],))
            assert tras_venta["cantidad_actual"] == cant_inicial - 3

        # gerente1 cancela la venta -> stock debe regresar exactamente al mismo lote_id
        client_gerente = app.test_client()
        assert _login(client_gerente, "gerente1").status_code == 302
        resp_dev_get = client_gerente.get(f"/pos/ventas/{venta_id}/devolver")
        assert resp_dev_get.status_code == 200
        csrf_g = _extraer_csrf(resp_dev_get.get_data(as_text=True))

        resp_dev_post = client_gerente.post(
            f"/pos/ventas/{venta_id}/devolver",
            data={
                "csrf_token": csrf_g,
                "modo": "total",
                "motivo": "Devolucion de prueba automatizada",
            },
            follow_redirects=False,
        )
        assert resp_dev_post.status_code == 302

        with app.app_context():
            tras_dev = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_orig["id"],))
            assert tras_dev["cantidad_actual"] == cant_inicial

            venta_row = query_one("SELECT estado FROM ventas WHERE id = %s", (venta_id,))
            assert venta_row["estado"] == "CANCELADA"

            mov_dev = query_one(
                """
                SELECT lote_id, tipo, cantidad
                FROM movimientos_inventario
                WHERE referencia_tipo = 'DEVOLUCION_VENTA' AND referencia_id = %s
                """,
                (venta_id,),
            )
            assert mov_dev is not None
            assert mov_dev["lote_id"] == lote_orig["id"]
            assert mov_dev["tipo"] == "ENTRADA_DEVOLUCION"
            assert mov_dev["cantidad"] == 3
    finally:
        if venta_id is not None:
            _limpiar_venta(app, venta_id, turno_snap, folio_orig)


def test_6_credito_multisucursal_excede_limite(app, client):
    assert _login(client, "cajero1").status_code == 302
    csrf_token = _extraer_csrf(client.get("/pos").get_data(as_text=True))

    # Cliente 1 (Juan Perez): limite $2,000, saldo acumulado $450 (SUC01+SUC02) -> disponible $1,550
    # 20 x Tempra 500 mg ($79) = $1,580 > $1,550 -> debe bloquearse
    resp = client.post(
        "/pos/vender",
        json={
            "turno_caja_id": 1,
            "cliente_id": 1,
            "forma_pago": "CREDITO",
            "items": [{"producto_id": 1, "cantidad": 20}],
        },
        headers={"X-CSRFToken": csrf_token},
    )
    assert resp.status_code == 400
    assert "crédito" in resp.get_json()["error"].lower()

    with app.app_context():
        cli = query_one("SELECT saldo_actual FROM clientes WHERE id = 1")
        assert cli["saldo_actual"] == Decimal("450.00")


def test_7_corte_de_caja_calcula_diferencia_exacta(app, client):
    assert _login(client, "cajero1").status_code == 302

    with app.app_context():
        folio_corte_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'CORTE'"
        )["ultimo_numero"]
        folio_venta_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'"
        )["ultimo_numero"]
        lote_tempra = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND numero_lote = 'LSUC01-001-A'"
        )
        cant_tempra_orig = lote_tempra["cantidad_actual"]

    turno_id = None
    venta_id = None
    try:
        # 1. Abrir turno en Caja 2 (id=2) con fondo inicial $500.00
        csrf_t = _extraer_csrf(client.get("/pos/turnos").get_data(as_text=True))
        resp_abrir = client.post(
            "/pos/turnos",
            data={
                "csrf_token": csrf_t,
                "accion": "abrir",
                "caja_id": "2",
                "fondo_inicial": "500.00",
                "observaciones": "Turno prueba corte",
            },
            follow_redirects=False,
        )
        assert resp_abrir.status_code == 302

        with app.app_context():
            turno = query_one(
                "SELECT id, folio, fondo_inicial, estado FROM turnos_caja WHERE caja_id = 2 AND estado = 'ABIERTO' ORDER BY id DESC LIMIT 1"
            )
            assert turno is not None
            assert turno["fondo_inicial"] == Decimal("500.00")
            turno_id = turno["id"]

        # 2. Venta en efectivo de 1 x Tempra 500 mg ($79.00) sobre el nuevo turno
        csrf_pos = _extraer_csrf(client.get("/pos").get_data(as_text=True))
        resp_venta = client.post(
            "/pos/vender",
            json={
                "turno_caja_id": turno_id,
                "forma_pago": "EFECTIVO",
                "monto_recibido": "100.00",
                "items": [{"producto_id": 1, "cantidad": 1}],
            },
            headers={"X-CSRFToken": csrf_pos},
        )
        assert resp_venta.status_code == 200
        venta_id = resp_venta.get_json()["venta_id"]

        # 3. Registrar retiro de $100.00
        csrf_t2 = _extraer_csrf(client.get("/pos/turnos").get_data(as_text=True))
        resp_retiro = client.post(
            "/pos/turnos",
            data={
                "csrf_token": csrf_t2,
                "accion": "retiro",
                "turno_caja_id": str(turno_id),
                "monto": "100.00",
                "motivo": "Resguardo de efectivo prueba",
            },
            follow_redirects=False,
        )
        assert resp_retiro.status_code == 302

        # 4. Cerrar turno con efectivo contado $470.00 (esperado = 500 + 79 - 100 = 479.00 -> dif = -9.00)
        csrf_t3 = _extraer_csrf(client.get("/pos/turnos").get_data(as_text=True))
        resp_cierre = client.post(
            "/pos/turnos",
            data={
                "csrf_token": csrf_t3,
                "accion": "cerrar",
                "turno_caja_id": str(turno_id),
                "efectivo_contado": "470.00",
                "observaciones": "Arqueo de prueba",
            },
            follow_redirects=False,
        )
        assert resp_cierre.status_code == 302

        with app.app_context():
            cerrado = query_one(
                """
                SELECT fondo_inicial, total_efectivo_esperado, total_retiros,
                       efectivo_contado, diferencia, estado
                FROM turnos_caja
                WHERE id = %s
                """,
                (turno_id,),
            )
            assert cerrado["estado"] == "CERRADO"
            assert cerrado["fondo_inicial"] == Decimal("500.00")
            assert cerrado["total_efectivo_esperado"] == Decimal("79.00")
            assert cerrado["total_retiros"] == Decimal("100.00")
            assert cerrado["efectivo_contado"] == Decimal("470.00")
            assert cerrado["diferencia"] == Decimal("-9.00")
    finally:
        with app.app_context():
            if venta_id is not None:
                execute(
                    "DELETE FROM movimientos_inventario WHERE referencia_tipo = 'VENTA' AND referencia_id = %s",
                    (venta_id,),
                )
                execute("DELETE FROM bitacora_auditoria WHERE entidad = 'ventas' AND entidad_id = %s", (str(venta_id),))
                execute("DELETE FROM ventas WHERE id = %s", (venta_id,))
            if turno_id is not None:
                execute("DELETE FROM retiros_caja WHERE turno_caja_id = %s", (turno_id,))
                execute("DELETE FROM bitacora_auditoria WHERE entidad = 'turnos_caja' AND entidad_id = %s", (str(turno_id),))
                execute("DELETE FROM bitacora_auditoria WHERE entidad = 'retiros_caja' AND detalle LIKE %s", ("%Resguardo de efectivo prueba%",))
                execute("DELETE FROM turnos_caja WHERE id = %s", (turno_id,))
            execute(
                "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                (cant_tempra_orig, lote_tempra["id"]),
            )
            execute(
                "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = 1 AND tipo_documento = 'CORTE'",
                (folio_corte_orig,),
            )
            execute(
                "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = 1 AND tipo_documento = 'VENTA'",
                (folio_venta_orig,),
            )
