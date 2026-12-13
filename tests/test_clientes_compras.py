import re
from datetime import date, timedelta
from decimal import Decimal
import pytest

from app import create_app
from app.db import execute, query_all, query_one


def _extraer_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "No se encontró csrf_token en el HTML."
    return match.group(1)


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


def _limpiar_orden_y_dependencias(app, orden_id: int, folios_orig: dict):
    with app.app_context():
        recepciones = query_all(
            "SELECT id FROM recepciones_compra WHERE orden_compra_id = %s",
            (orden_id,),
        )
        rec_ids = [r["id"] for r in recepciones]

        lotes_a_borrar = []
        for rid in rec_ids:
            det_rec = query_all(
                "SELECT lote_id FROM recepciones_compra_detalle WHERE recepcion_id = %s",
                (rid,),
            )
            lotes_a_borrar.extend([d["lote_id"] for d in det_rec])

            cxps = query_all(
                "SELECT id FROM cuentas_por_pagar WHERE recepcion_id = %s",
                (rid,),
            )
            for cxp in cxps:
                execute("DELETE FROM pagos_proveedores WHERE cuenta_por_pagar_id = %s", (cxp["id"],))
                execute("DELETE FROM bitacora_auditoria WHERE entidad = 'pagos_proveedores' AND detalle LIKE %s", (f"%CxP #{cxp['id']}%",))
                execute("DELETE FROM cuentas_por_pagar WHERE id = %s", (cxp["id"],))

            execute(
                "DELETE FROM movimientos_inventario WHERE referencia_tipo = 'RECEPCION' AND referencia_id = %s",
                (rid,),
            )
            execute("DELETE FROM bitacora_auditoria WHERE entidad = 'recepciones_compra' AND entidad_id = %s", (str(rid),))
            execute("DELETE FROM recepciones_compra WHERE id = %s", (rid,))

        for lid in set(lotes_a_borrar):
            execute("DELETE FROM libro_controlados WHERE lote_id = %s", (lid,))
            execute("DELETE FROM lotes WHERE id = %s", (lid,))

        execute("DELETE FROM bitacora_auditoria WHERE entidad = 'ordenes_compra' AND entidad_id = %s", (str(orden_id),))
        execute("DELETE FROM ordenes_compra WHERE id = %s", (orden_id,))

        for (suc_id, tipo_doc), num_orig in folios_orig.items():
            execute(
                "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = %s AND tipo_documento = %s",
                (num_orig, suc_id, tipo_doc),
            )


@pytest.fixture()
def app():
    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_1_credito_multisucursal_y_abono_en_suc03(app, client):
    # cajero3 (SUC03) consulta ficha de Juan Perez (id=1, saldo=$450 de SUC01+SUC02)
    assert _login(client, "cajero3").status_code == 302

    with app.app_context():
        saldo_orig = query_one("SELECT saldo_actual FROM clientes WHERE id = 1")["saldo_actual"]
        assert saldo_orig == Decimal("450.00")

    abono_id = None
    try:
        resp_det = client.get("/clientes/1")
        assert resp_det.status_code == 200
        html_det = resp_det.get_data(as_text=True)
        assert "SUC01" in html_det and "SUC02" in html_det
        csrf_token = _extraer_csrf(html_det)

        # 1) Intentar abono mayor al saldo ($500 > $450) -> bloqueado, saldo sin cambios
        resp_exceso = client.post(
            "/clientes/1/abono",
            data={
                "csrf_token": csrf_token,
                "monto": "500.00",
                "forma_pago": "EFECTIVO",
                "observaciones": "Abono excesivo prueba",
            },
            follow_redirects=True,
        )
        assert resp_exceso.status_code == 200
        assert "excede el saldo actual" in resp_exceso.get_data(as_text=True).lower()
        with app.app_context():
            assert query_one("SELECT saldo_actual FROM clientes WHERE id = 1")["saldo_actual"] == Decimal("450.00")

        # 2) Registrar abono valido de $150.00 en SUC03 -> saldo baja a $300.00 y sucursal_id=3
        csrf_2 = _extraer_csrf(resp_exceso.get_data(as_text=True))
        resp_ok = client.post(
            "/clientes/1/abono",
            data={
                "csrf_token": csrf_2,
                "monto": "150.00",
                "forma_pago": "EFECTIVO",
                "observaciones": "Abono prueba SUC03",
            },
            follow_redirects=False,
        )
        assert resp_ok.status_code == 302

        with app.app_context():
            saldo_nuevo = query_one("SELECT saldo_actual FROM clientes WHERE id = 1")["saldo_actual"]
            assert saldo_nuevo == Decimal("300.00")

            abono = query_one(
                "SELECT id, sucursal_id, monto, forma_pago FROM abonos_credito WHERE cliente_id = 1 ORDER BY id DESC LIMIT 1"
            )
            assert abono is not None
            assert abono["sucursal_id"] == 3
            assert abono["monto"] == Decimal("150.00")
            abono_id = abono["id"]
    finally:
        with app.app_context():
            if abono_id is not None:
                execute("DELETE FROM bitacora_auditoria WHERE entidad = 'abonos_credito' AND entidad_id = %s", (str(abono_id),))
                execute("DELETE FROM abonos_credito WHERE id = %s", (abono_id,))
            execute("UPDATE clientes SET saldo_actual = %s WHERE id = 1", (saldo_orig,))


def test_2_orden_compra_recepcion_lote_y_cxp(app, client):
    assert _login(client, "almacen1").status_code == 302

    with app.app_context():
        folios_orig = {
            (1, "ORDEN_COMPRA"): query_one(
                "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'ORDEN_COMPRA'"
            )["ultimo_numero"],
            (1, "RECEPCION"): query_one(
                "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'RECEPCION'"
            )["ultimo_numero"],
        }

    orden_id = None
    try:
        # 1) Crear OC en BORRADOR para SUC01 con Proveedor 1 (Nadro, 30 dias credito)
        csrf_oc = _extraer_csrf(client.get("/compras/ordenes/nueva").get_data(as_text=True))
        resp_oc = client.post(
            "/compras/ordenes/nueva",
            data={
                "csrf_token": csrf_oc,
                "proveedor_id": "1",
                "estado_inicial": "BORRADOR",
                "observaciones": "OC prueba automatizada",
                "producto_id": ["1"],
                "sucursal_destino_id": ["1"],
                "cantidad_pedida": ["10"],
                "costo_unitario": ["48.00"],
            },
            follow_redirects=False,
        )
        assert resp_oc.status_code == 302

        with app.app_context():
            oc = query_one("SELECT id, folio, estado, total FROM ordenes_compra ORDER BY id DESC LIMIT 1")
            assert oc is not None and oc["estado"] == "BORRADOR"
            assert oc["total"] == Decimal("480.00")
            orden_id = oc["id"]
            det = query_one("SELECT id FROM ordenes_compra_detalle WHERE orden_compra_id = %s", (orden_id,))

        # 2) Transicionar BORRADOR -> ENVIADA
        csrf_det = _extraer_csrf(client.get(f"/compras/ordenes/{orden_id}").get_data(as_text=True))
        resp_env = client.post(
            f"/compras/ordenes/{orden_id}/estado",
            data={"csrf_token": csrf_det, "estado": "ENVIADA"},
            follow_redirects=False,
        )
        assert resp_env.status_code == 302

        # 3) Recibir mercancia con lote y caducidad futura
        csrf_rec = _extraer_csrf(client.get(f"/compras/ordenes/{orden_id}/recibir").get_data(as_text=True))
        caducidad_futura = (date.today() + timedelta(days=365)).isoformat()
        resp_rec = client.post(
            f"/compras/ordenes/{orden_id}/recibir",
            data={
                "csrf_token": csrf_rec,
                "numero_factura": "FAC-TEST-001",
                f"cantidad_{det['id']}": "10",
                f"numero_lote_{det['id']}": "L-COMPRA-TST01",
                f"fecha_caducidad_{det['id']}": caducidad_futura,
                f"costo_unitario_{det['id']}": "48.00",
            },
            follow_redirects=False,
        )
        assert resp_rec.status_code == 302

        with app.app_context():
            lote = query_one(
                "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND numero_lote = 'L-COMPRA-TST01'"
            )
            assert lote is not None and lote["cantidad_actual"] == 10

            mov = query_one(
                "SELECT tipo, cantidad FROM movimientos_inventario WHERE lote_id = %s AND tipo = 'ENTRADA_COMPRA'",
                (lote["id"],),
            )
            assert mov is not None and mov["cantidad"] == 10

            oc_after = query_one("SELECT estado FROM ordenes_compra WHERE id = %s", (orden_id,))
            assert oc_after["estado"] == "RECIBIDA"

            cxp = query_one(
                """
                SELECT id, monto_total, saldo_pendiente, fecha_emision, fecha_vencimiento, estado
                FROM cuentas_por_pagar
                WHERE numero_factura = 'FAC-TEST-001'
                ORDER BY id DESC LIMIT 1
                """
            )
            assert cxp is not None
            assert cxp["monto_total"] == Decimal("480.00")
            assert cxp["saldo_pendiente"] == Decimal("480.00")
            assert cxp["estado"] == "PENDIENTE"
            assert cxp["fecha_vencimiento"] == date.today() + timedelta(days=30)

        # 4) Pagar parcialmente y liquidar CxP como gerente1
        client_g1 = app.test_client()
        assert _login(client_g1, "gerente1").status_code == 302
        csrf_cxp = _extraer_csrf(client_g1.get("/compras/cxp").get_data(as_text=True))
        resp_p1 = client_g1.post(
            f"/compras/cxp/{cxp['id']}/pagar",
            data={"csrf_token": csrf_cxp, "monto": "200.00", "forma_pago": "TRANSFERENCIA", "referencia": "SPEI-1"},
            follow_redirects=False,
        )
        assert resp_p1.status_code == 302
        with app.app_context():
            cxp_p1 = query_one("SELECT saldo_pendiente, estado FROM cuentas_por_pagar WHERE id = %s", (cxp["id"],))
            assert cxp_p1["saldo_pendiente"] == Decimal("280.00")
            assert cxp_p1["estado"] == "PARCIAL"

        csrf_cxp2 = _extraer_csrf(client_g1.get("/compras/cxp").get_data(as_text=True))
        resp_p2 = client_g1.post(
            f"/compras/cxp/{cxp['id']}/pagar",
            data={"csrf_token": csrf_cxp2, "monto": "280.00", "forma_pago": "TRANSFERENCIA", "referencia": "SPEI-2"},
            follow_redirects=False,
        )
        assert resp_p2.status_code == 302
        with app.app_context():
            cxp_p2 = query_one("SELECT saldo_pendiente, estado FROM cuentas_por_pagar WHERE id = %s", (cxp["id"],))
            assert cxp_p2["saldo_pendiente"] == Decimal("0.00")
            assert cxp_p2["estado"] == "PAGADA"
    finally:
        if orden_id is not None:
            _limpiar_orden_y_dependencias(app, orden_id, folios_orig)


def test_3_compra_centralizada_reparto_aislamiento_recepcion(app, client):
    # admin crea OC centralizada con reparto: partida para SUC01 y partida para SUC02
    assert _login(client, "admin").status_code == 302

    with app.app_context():
        folios_orig = {
            (1, "ORDEN_COMPRA"): query_one(
                "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'ORDEN_COMPRA'"
            )["ultimo_numero"],
            (1, "RECEPCION"): query_one(
                "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'RECEPCION'"
            )["ultimo_numero"],
        }

    orden_id = None
    try:
        csrf_admin = _extraer_csrf(client.get("/compras/ordenes/nueva").get_data(as_text=True))
        resp_oc = client.post(
            "/compras/ordenes/nueva",
            data={
                "csrf_token": csrf_admin,
                "proveedor_id": "2",
                "es_centralizada": "1",
                "estado_inicial": "ENVIADA",
                "observaciones": "OC centralizada reparto SUC01 y SUC02",
                "producto_id": ["2", "2"],
                "sucursal_destino_id": ["1", "2"],
                "cantidad_pedida": ["5", "6"],
                "costo_unitario": ["14.00", "14.00"],
            },
            follow_redirects=False,
        )
        assert resp_oc.status_code == 302

        with app.app_context():
            oc = query_one("SELECT id, es_centralizada, estado FROM ordenes_compra ORDER BY id DESC LIMIT 1")
            assert oc is not None and oc["es_centralizada"] == 1 and oc["estado"] == "ENVIADA"
            orden_id = oc["id"]
            det_s1 = query_one(
                "SELECT id FROM ordenes_compra_detalle WHERE orden_compra_id = %s AND sucursal_destino_id = 1",
                (orden_id,),
            )
            det_s2 = query_one(
                "SELECT id FROM ordenes_compra_detalle WHERE orden_compra_id = %s AND sucursal_destino_id = 2",
                (orden_id,),
            )
            assert det_s1 is not None and det_s2 is not None

        # almacen1 (SUC01) intenta recibir la partida de SUC02 -> debe devolver 403
        client_a1 = app.test_client()
        assert _login(client_a1, "almacen1").status_code == 302
        csrf_a1 = _extraer_csrf(client_a1.get(f"/compras/ordenes/{orden_id}/recibir").get_data(as_text=True))
        caducidad_futura = (date.today() + timedelta(days=300)).isoformat()

        resp_403 = client_a1.post(
            f"/compras/ordenes/{orden_id}/recibir",
            data={
                "csrf_token": csrf_a1,
                "numero_factura": "FAC-HACK-S2",
                f"cantidad_{det_s2['id']}": "6",
                f"numero_lote_{det_s2['id']}": "L-HACK-S2",
                f"fecha_caducidad_{det_s2['id']}": caducidad_futura,
                f"costo_unitario_{det_s2['id']}": "14.00",
            },
            follow_redirects=False,
        )
        assert resp_403.status_code == 403

        # almacen1 SI puede recibir la partida de SUC01 -> OC pasa a PARCIAL
        resp_ok = client_a1.post(
            f"/compras/ordenes/{orden_id}/recibir",
            data={
                "csrf_token": csrf_a1,
                "numero_factura": "FAC-CENT-S1",
                f"cantidad_{det_s1['id']}": "5",
                f"numero_lote_{det_s1['id']}": "L-CENT-S1-TST",
                f"fecha_caducidad_{det_s1['id']}": caducidad_futura,
                f"costo_unitario_{det_s1['id']}": "14.00",
            },
            follow_redirects=False,
        )
        assert resp_ok.status_code == 302

        with app.app_context():
            oc_after = query_one("SELECT estado FROM ordenes_compra WHERE id = %s", (orden_id,))
            assert oc_after["estado"] == "PARCIAL"
            d1_after = query_one("SELECT cantidad_recibida FROM ordenes_compra_detalle WHERE id = %s", (det_s1["id"],))
            d2_after = query_one("SELECT cantidad_recibida FROM ordenes_compra_detalle WHERE id = %s", (det_s2["id"],))
            assert d1_after["cantidad_recibida"] == 5
            assert d2_after["cantidad_recibida"] == 0
    finally:
        if orden_id is not None:
            _limpiar_orden_y_dependencias(app, orden_id, folios_orig)


def test_4_sugerencia_pedido_detecta_exceso_en_suc01_para_suc03(client):
    # En SUC03, Tempra 500 mg tiene stock 0 y SUC01 tiene exceso (40 > minimo 10 * 2)
    assert _login(client, "almacen3").status_code == 302
    resp = client.get("/compras/sugerencia")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Tempra 500 mg" in html
    assert "TRASPASO SUGERIDO" in html
    assert "SUC01" in html


def test_5_permisos_cajero_403_en_compras_y_limite_credito(app, client):
    assert _login(client, "cajero1").status_code == 302

    # Cajero recibe 403 en todo el modulo de compras
    assert client.get("/compras/proveedores").status_code == 403
    assert client.get("/compras/ordenes").status_code == 403
    assert client.get("/compras/sugerencia").status_code == 403
    assert client.get("/compras/cxp").status_code == 403

    # Cajero recibe 403 si intenta modificar limite_credito de un cliente por POST
    csrf_cli = _extraer_csrf(client.get("/clientes/1/editar").get_data(as_text=True))
    resp_403 = client.post(
        "/clientes/1/editar",
        data={
            "csrf_token": csrf_cli,
            "nombre_completo": "Juan Pérez Domínguez",
            "telefono": "722-301-1122",
            "credito_activo": "1",
            "limite_credito": "99999.00",
            "dias_credito": "90",
        },
        follow_redirects=False,
    )
    assert resp_403.status_code == 403

    with app.app_context():
        cli = query_one("SELECT limite_credito FROM clientes WHERE id = 1")
        assert cli["limite_credito"] == Decimal("2000.00")
