import re
import pytest

from app import create_app
from app.db import execute, query_all, query_one
from app.inventario.services import descontar_fefo


def _extraer_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match is not None, "No se encontró csrf_token en la respuesta HTML."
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


@pytest.fixture()
def app():
    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_1_descuento_fefo_consume_lote_mas_proximo_primero(app):
    with app.app_context():
        lote_18d = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND producto_id = 2 AND numero_lote = 'L-FEFO-18D'"
        )
        lote_regular = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND producto_id = 2 AND numero_lote = 'LSUC01-002-A'"
        )
        assert lote_18d is not None and lote_18d["cantidad_actual"] == 12
        assert lote_regular is not None and lote_regular["cantidad_actual"] == 40

        cant_orig_18d = lote_18d["cantidad_actual"]
        cant_orig_reg = lote_regular["cantidad_actual"]

        try:
            afectados = descontar_fefo(
                sucursal_id=1,
                producto_id=2,
                cantidad=15,
                tipo_movimiento="SALIDA_VENTA",
                usuario_id=5,
                referencia_tipo="TEST_FEFO",
                motivo="Prueba unitaria FEFO",
            )

            assert len(afectados) == 2
            assert afectados[0]["numero_lote"] == "L-FEFO-18D"
            assert afectados[0]["cantidad"] == 12
            assert afectados[1]["numero_lote"] == "LSUC01-002-A"
            assert afectados[1]["cantidad"] == 3

            after_18d = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_18d["id"],))
            after_reg = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_regular["id"],))
            assert after_18d["cantidad_actual"] == 0
            assert after_reg["cantidad_actual"] == 37

            movs = query_all(
                """
                SELECT lote_id, tipo, cantidad, stock_anterior, stock_nuevo
                FROM movimientos_inventario
                WHERE referencia_tipo = 'TEST_FEFO'
                ORDER BY id ASC
                """
            )
            assert len(movs) == 2
            assert movs[0]["lote_id"] == lote_18d["id"] and movs[0]["cantidad"] == 12
            assert movs[0]["stock_anterior"] == 12 and movs[0]["stock_nuevo"] == 0
            assert movs[1]["lote_id"] == lote_regular["id"] and movs[1]["cantidad"] == 3
            assert movs[1]["stock_anterior"] == 40 and movs[1]["stock_nuevo"] == 37
        finally:
            execute("DELETE FROM movimientos_inventario WHERE referencia_tipo = 'TEST_FEFO'")
            execute("UPDATE lotes SET cantidad_actual = %s WHERE id = %s", (cant_orig_18d, lote_18d["id"]))
            execute("UPDATE lotes SET cantidad_actual = %s WHERE id = %s", (cant_orig_reg, lote_regular["id"]))


def test_2_bloqueo_lotes_caducados_en_fefo(app):
    with app.app_context():
        lote_vigente = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND producto_id = 1 AND numero_lote = 'LSUC01-001-A'"
        )
        lote_caducado = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND producto_id = 1 AND numero_lote = 'L-CADUCADO-01'"
        )
        assert lote_vigente is not None
        assert lote_caducado is not None and lote_caducado["cantidad_actual"] == 5
        cant_orig_vigente = lote_vigente["cantidad_actual"]

        try:
            # Dejar el producto 1 en SUC01 unicamente con el lote caducado L-CADUCADO-01
            execute("UPDATE lotes SET cantidad_actual = 0 WHERE id = %s", (lote_vigente["id"],))

            with pytest.raises(ValueError) as exc_info:
                descontar_fefo(
                    sucursal_id=1,
                    producto_id=1,
                    cantidad=1,
                    tipo_movimiento="SALIDA_VENTA",
                    usuario_id=5,
                    referencia_tipo="TEST_CADUCADO",
                    motivo="Intento con lote caducado",
                )

            mensaje = str(exc_info.value).lower()
            assert "caducados" in mensaje or "vigente" in mensaje

            # Confirmar que el lote caducado no fue descontado
            after_cad = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_caducado["id"],))
            assert after_cad["cantidad_actual"] == 5
        finally:
            execute(
                "UPDATE lotes SET cantidad_actual = %s WHERE id = %s",
                (cant_orig_vigente, lote_vigente["id"]),
            )


def test_3_sustitutos_y_precio_especial_suc03(client):
    assert _login(client, "dueno").status_code == 302

    # En SUC01: Tempra 500 mg ($79.00) debe sugerir Paracetamol GI 500 mg ($29.00)
    resp_det_suc1 = client.get("/catalogo/1")
    assert resp_det_suc1.status_code == 200
    html_suc1 = resp_det_suc1.get_data(as_text=True)
    assert "Tempra 500 mg" in html_suc1
    assert "$79.00" in html_suc1
    assert "Paracetamol GI 500 mg" in html_suc1
    assert "$29.00" in html_suc1
    assert "SUC01" in html_suc1 and "SUC02" in html_suc1 and "SUC03" in html_suc1

    # Cambiar a SUC03 (id=3) y verificar precio especial de Tempra 500 mg ($84.00)
    resp_sel = client.get("/sucursales/seleccionar")
    csrf_token = _extraer_csrf(resp_sel.get_data(as_text=True))
    resp_switch = client.post(
        "/sucursales/seleccionar",
        data={"csrf_token": csrf_token, "sucursal_id": "3"},
        follow_redirects=False,
    )
    assert resp_switch.status_code == 302

    resp_det_suc3 = client.get("/catalogo/1")
    assert resp_det_suc3.status_code == 200
    html_suc3 = resp_det_suc3.get_data(as_text=True)
    assert "$84.00" in html_suc3
    assert "Precio especial" in html_suc3

    # Verificar tambien en el endpoint JSON /catalogo/api/buscar
    resp_api = client.get("/catalogo/api/buscar?q=Tempra")
    assert resp_api.status_code == 200
    items = resp_api.get_json()
    tempra = next((item for item in items if item["id"] == 1), None)
    assert tempra is not None
    assert tempra["precio_venta_vigente"] == 84.0


def test_4_permisos_cajero_sin_costos_y_403_en_rutas_restringidas(client):
    assert _login(client, "cajero1").status_code == 302

    # Cajero puede consultar /catalogo pero NO debe ver costos
    resp_cat = client.get("/catalogo?q=Tempra")
    assert resp_cat.status_code == 200
    html_cat = resp_cat.get_data(as_text=True)
    assert "Tempra 500 mg" in html_cat
    assert "$79.00" in html_cat
    assert "Costo base" not in html_cat
    assert "$48.00" not in html_cat

    # En ficha /catalogo/1 tampoco ve costos ni costo unitario de lotes
    resp_det = client.get("/catalogo/1")
    assert resp_det.status_code == 200
    html_det = resp_det.get_data(as_text=True)
    assert "Costo compra base" not in html_det
    assert "Costo unitario" not in html_det
    assert "$48.00" not in html_det

    # En /inventario tampoco ve columna de costo
    resp_inv = client.get("/inventario")
    assert resp_inv.status_code == 200
    assert "Costo unit." not in resp_inv.get_data(as_text=True)

    # Rutas restringidas deben devolver 403
    assert client.get("/catalogo/nuevo").status_code == 403
    assert client.get("/catalogo/1/editar").status_code == 403
    assert client.get("/inventario/entrada").status_code == 403
    assert client.get("/inventario/conteo").status_code == 403
    assert client.get("/inventario/movimientos").status_code == 403


def test_5_conteo_fisico_genera_folio_y_ajuste_y_revierte(app, client):
    assert _login(client, "almacen1").status_code == 302

    with app.app_context():
        lote = query_one(
            "SELECT id, cantidad_actual FROM lotes WHERE sucursal_id = 1 AND numero_lote = 'LSUC01-003-A' LIMIT 1"
        )
        assert lote is not None
        cant_orig = lote["cantidad_actual"]
        folio_orig = query_one(
            "SELECT ultimo_numero FROM folios_consecutivos WHERE sucursal_id = 1 AND tipo_documento = 'CONTEO'"
        )["ultimo_numero"]

    conteo_id = None
    try:
        resp_get = client.get("/inventario/conteo")
        assert resp_get.status_code == 200
        csrf_token = _extraer_csrf(resp_get.get_data(as_text=True))

        resp_post = client.post(
            "/inventario/conteo",
            data={
                "csrf_token": csrf_token,
                f"fisica_{lote['id']}": str(cant_orig + 2),
                f"motivo_{lote['id']}": "Prueba conteo fisico",
                "observaciones": "Conteo automatizado pytest",
            },
            follow_redirects=False,
        )
        assert resp_post.status_code == 302

        with app.app_context():
            conteo = query_one(
                "SELECT id, folio, estado FROM conteos_fisicos WHERE sucursal_id = 1 ORDER BY id DESC LIMIT 1"
            )
            assert conteo is not None
            assert conteo["folio"].startswith("SUC01-CNT-")
            assert conteo["estado"] == "APLICADO"
            conteo_id = conteo["id"]

            det = query_one(
                "SELECT cantidad_sistema, cantidad_fisica, diferencia FROM conteos_fisicos_detalle WHERE conteo_id = %s",
                (conteo_id,),
            )
            assert det["cantidad_sistema"] == cant_orig
            assert det["cantidad_fisica"] == cant_orig + 2
            assert det["diferencia"] == 2

            mov = query_one(
                """
                SELECT tipo, cantidad, stock_anterior, stock_nuevo
                FROM movimientos_inventario
                WHERE referencia_tipo = 'CONTEO' AND referencia_id = %s
                """,
                (conteo_id,),
            )
            assert mov is not None
            assert mov["tipo"] == "ENTRADA_AJUSTE"
            assert mov["cantidad"] == 2
            assert mov["stock_nuevo"] == cant_orig + 2

            after_lote = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote["id"],))
            assert after_lote["cantidad_actual"] == cant_orig + 2
    finally:
        with app.app_context():
            if conteo_id is not None:
                execute(
                    "DELETE FROM movimientos_inventario WHERE referencia_tipo = 'CONTEO' AND referencia_id = %s",
                    (conteo_id,),
                )
                execute(
                    "DELETE FROM bitacora_auditoria WHERE entidad = 'conteos_fisicos' AND entidad_id = %s",
                    (str(conteo_id),),
                )
                execute("DELETE FROM conteos_fisicos WHERE id = %s", (conteo_id,))
            execute("UPDATE lotes SET cantidad_actual = %s WHERE id = %s", (cant_orig, lote["id"]))
            execute(
                "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = 1 AND tipo_documento = 'CONTEO'",
                (folio_orig,),
            )


def test_6_baja_directa_lote_caducado(app, client):
    with app.app_context():
        lote_cad = query_one(
            """
            SELECT id, cantidad_actual, activo
            FROM lotes
            WHERE sucursal_id = 1 AND numero_lote = 'L-CADUCADO-01'
            LIMIT 1
            """
        )
        lote_vigente = query_one(
            """
            SELECT id, cantidad_actual
            FROM lotes
            WHERE sucursal_id = 1 AND numero_lote = 'LSUC01-001-A'
            LIMIT 1
            """
        )
        assert lote_cad is not None and lote_cad["cantidad_actual"] == 5
        assert lote_vigente is not None and lote_vigente["cantidad_actual"] > 0

        lote_cad_id = lote_cad["id"]
        cant_orig = lote_cad["cantidad_actual"]
        activo_orig = lote_cad["activo"]
        cant_vig_orig = lote_vigente["cantidad_actual"]

    try:
        # 1) Cajero no tiene permiso (403)
        assert _login(client, "cajero1").status_code == 302
        resp_alertas_caj = client.get("/inventario/alertas")
        assert resp_alertas_caj.status_code == 200
        html_caj = resp_alertas_caj.get_data(as_text=True)
        assert "Dar de baja caducado" not in html_caj
        csrf_caj = _extraer_csrf(html_caj)
        resp_caj_post = client.post(
            f"/inventario/lotes/{lote_cad_id}/baja-caducado",
            data={"csrf_token": csrf_caj, "motivo": "Intento cajero"},
            follow_redirects=False,
        )
        assert resp_caj_post.status_code == 403

        # 2) Almacen1 (SUC01) ve el boton en /inventario/alertas
        client_alm = app.test_client()
        assert _login(client_alm, "almacen1").status_code == 302
        resp_alertas = client_alm.get("/inventario/alertas")
        assert resp_alertas.status_code == 200
        html_alertas = resp_alertas.get_data(as_text=True)
        assert "L-CADUCADO-01" in html_alertas
        assert "Dar de baja caducado" in html_alertas
        csrf_token = _extraer_csrf(html_alertas)

        # 3) Intentar dar de baja un lote vigente no modifica su stock
        resp_vig = client_alm.post(
            f"/inventario/lotes/{lote_vigente['id']}/baja-caducado",
            data={"csrf_token": csrf_token, "motivo": "Prueba vigente"},
            follow_redirects=False,
        )
        assert resp_vig.status_code == 302
        with app.app_context():
            after_vig = query_one(
                "SELECT cantidad_actual FROM lotes WHERE id = %s",
                (lote_vigente["id"],),
            )
            assert after_vig["cantidad_actual"] == cant_vig_orig

        # 4) Dar de baja el lote caducado L-CADUCADO-01
        resp_baja = client_alm.post(
            f"/inventario/lotes/{lote_cad_id}/baja-caducado",
            data={"csrf_token": csrf_token, "motivo": "Baja por caducidad prueba"},
            follow_redirects=False,
        )
        assert resp_baja.status_code == 302

        with app.app_context():
            after_cad = query_one(
                "SELECT cantidad_actual, activo FROM lotes WHERE id = %s",
                (lote_cad_id,),
            )
            assert after_cad["cantidad_actual"] == 0
            assert after_cad["activo"] == 0

            mov = query_one(
                """
                SELECT tipo, cantidad, stock_anterior, stock_nuevo, motivo
                FROM movimientos_inventario
                WHERE sucursal_id = 1
                  AND lote_id = %s
                  AND tipo = 'SALIDA_CADUCADO'
                  AND referencia_tipo = 'BAJA_CADUCIDAD'
                ORDER BY id DESC
                LIMIT 1
                """,
                (lote_cad_id,),
            )
            assert mov is not None
            assert mov["cantidad"] == cant_orig
            assert mov["stock_anterior"] == cant_orig
            assert mov["stock_nuevo"] == 0
            assert mov["motivo"] == "Baja por caducidad prueba"

            en_alerta = query_one(
                "SELECT lote_id FROM v_alertas_caducidad WHERE lote_id = %s",
                (lote_cad_id,),
            )
            assert en_alerta is None

            bit = query_one(
                """
                SELECT accion, modulo, sucursal_id
                FROM bitacora_auditoria
                WHERE modulo = 'INVENTARIO'
                  AND accion = 'BAJA_CADUCADO'
                  AND entidad = 'lotes'
                  AND entidad_id = %s
                ORDER BY id DESC
                LIMIT 1
                """,
                (str(lote_cad_id),),
            )
            assert bit is not None
            assert bit["sucursal_id"] == 1

        # 5) Primera carga muestra mensaje de confirmacion y ya no ofrece boton de baja;
        # la segunda carga confirma que L-CADUCADO-01 desaparecio por completo de las alertas.
        resp_alertas_flash = client_alm.get("/inventario/alertas")
        assert resp_alertas_flash.status_code == 200
        html_flash = resp_alertas_flash.get_data(as_text=True)
        assert "dado de baja correctamente" in html_flash
        assert "Dar de baja caducado" not in html_flash

        resp_alertas_after = client_alm.get("/inventario/alertas")
        assert resp_alertas_after.status_code == 200
        assert "L-CADUCADO-01" not in resp_alertas_after.get_data(as_text=True)
    finally:
        with app.app_context():
            execute(
                """
                DELETE FROM movimientos_inventario
                WHERE lote_id = %s AND referencia_tipo = 'BAJA_CADUCIDAD' AND motivo = 'Baja por caducidad prueba'
                """,
                (lote_cad_id,),
            )
            execute(
                """
                DELETE FROM bitacora_auditoria
                WHERE modulo = 'INVENTARIO' AND accion = 'BAJA_CADUCADO' AND entidad = 'lotes' AND entidad_id = %s
                """,
                (str(lote_cad_id),),
            )
            execute(
                "UPDATE lotes SET cantidad_actual = %s, activo = %s WHERE id = %s",
                (cant_orig, activo_orig, lote_cad_id),
            )
