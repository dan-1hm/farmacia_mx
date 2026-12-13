import re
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


def _snapshot_folios_traspaso(app) -> dict[int, int]:
    with app.app_context():
        rows = query_all(
            "SELECT sucursal_id, ultimo_numero FROM folios_consecutivos WHERE tipo_documento = 'TRASPASO'"
        )
        return {r["sucursal_id"]: r["ultimo_numero"] for r in rows}


def _limpiar_traspaso(app, traspaso_id: int, folios_orig: dict[int, int]):
    with app.app_context():
        detalles = query_all(
            """
            SELECT lote_origen_id, lote_destino_id, cantidad_enviada, cantidad_recibida
            FROM traspasos_detalle
            WHERE traspaso_id = %s
            """,
            (traspaso_id,),
        )

        execute("DELETE FROM libro_controlados WHERE traspaso_id = %s", (traspaso_id,))
        execute(
            "DELETE FROM movimientos_inventario WHERE referencia_tipo = 'TRASPASO' AND referencia_id = %s",
            (traspaso_id,),
        )
        execute(
            "DELETE FROM bitacora_auditoria WHERE entidad = 'traspasos' AND entidad_id = %s",
            (str(traspaso_id),),
        )

        # Romper referencias FK antes de borrar lotes destino nuevos
        execute("DELETE FROM traspasos WHERE id = %s", (traspaso_id,))

        for d in detalles:
            if d["lote_origen_id"] and int(d["cantidad_enviada"]) > 0:
                execute(
                    "UPDATE lotes SET cantidad_actual = cantidad_actual + %s WHERE id = %s",
                    (d["cantidad_enviada"], d["lote_origen_id"]),
                )
            if d["lote_destino_id"]:
                # Los lotes destino creados por el traspaso llevan el numero_lote de SUC01 en otra sucursal
                execute("DELETE FROM lotes WHERE id = %s", (d["lote_destino_id"],))

        for suc_id, num in folios_orig.items():
            execute(
                "UPDATE folios_consecutivos SET ultimo_numero = %s WHERE sucursal_id = %s AND tipo_documento = 'TRASPASO'",
                (num, suc_id),
            )


@pytest.fixture()
def app():
    application = create_app()
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def test_1_flujo_completo_traspaso_normal_suc01_a_suc03(app, client):
    folios_orig = _snapshot_folios_traspaso(app)
    with app.app_context():
        lote_orig = query_one(
            """
            SELECT id, numero_lote, fecha_caducidad, cantidad_actual, costo_unitario
            FROM lotes
            WHERE sucursal_id = 1 AND producto_id = 1 AND numero_lote = 'LSUC01-001-A'
            """
        )
        assert lote_orig is not None
        cant_orig = lote_orig["cantidad_actual"]

    traspaso_id = None
    try:
        # 1) almacen1 (SUC01) crea envio directo de 5 unidades de Tempra 500 mg a SUC03
        assert _login(client, "almacen1").status_code == 302
        csrf_new = _extraer_csrf(client.get("/traspasos/nuevo?modo=envio").get_data(as_text=True))
        resp_new = client.post(
            "/traspasos/nuevo",
            data={
                "csrf_token": csrf_new,
                "modo": "envio",
                "otra_sucursal_id": "3",
                "observaciones": "Traspaso normal prueba",
                "lote_origen_id": [str(lote_orig["id"])],
                "cantidad_envio": ["5"],
            },
            follow_redirects=False,
        )
        assert resp_new.status_code == 302

        with app.app_context():
            tr = query_one("SELECT id, estado FROM traspasos ORDER BY id DESC LIMIT 1")
            assert tr is not None and tr["estado"] == "APROBADO"
            traspaso_id = tr["id"]
            det = query_one("SELECT id FROM traspasos_detalle WHERE traspaso_id = %s", (traspaso_id,))

        # 2) almacen1 despacha el traspaso (EN_TRANSITO)
        csrf_det = _extraer_csrf(client.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        resp_env = client.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_det,
                f"lote_origen_{det['id']}": str(lote_orig["id"]),
                f"cantidad_enviada_{det['id']}": "5",
            },
            follow_redirects=False,
        )
        assert resp_env.status_code == 302

        with app.app_context():
            orig_after = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (lote_orig["id"],))
            assert orig_after["cantidad_actual"] == cant_orig - 5

        # 3) almacen3 (SUC03) confirma recepcion de las 5 unidades
        client_a3 = app.test_client()
        assert _login(client_a3, "almacen3").status_code == 302
        csrf_a3 = _extraer_csrf(client_a3.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        resp_rec = client_a3.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a3,
                f"cantidad_recibida_{det['id']}": "5",
                f"motivo_diferencia_{det['id']}": "",
            },
            follow_redirects=False,
        )
        assert resp_rec.status_code == 302

        with app.app_context():
            tr_fin = query_one("SELECT estado FROM traspasos WHERE id = %s", (traspaso_id,))
            assert tr_fin["estado"] == "RECIBIDO"

            det_fin = query_one("SELECT lote_destino_id, cantidad_recibida FROM traspasos_detalle WHERE id = %s", (det["id"],))
            assert det_fin["cantidad_recibida"] == 5 and det_fin["lote_destino_id"] is not None

            lote_dest = query_one("SELECT * FROM lotes WHERE id = %s", (det_fin["lote_destino_id"],))
            assert lote_dest["sucursal_id"] == 3
            assert lote_dest["numero_lote"] == lote_orig["numero_lote"]
            assert lote_dest["fecha_caducidad"] == lote_orig["fecha_caducidad"]
            assert lote_dest["costo_unitario"] == lote_orig["costo_unitario"]
            assert lote_dest["cantidad_actual"] == 5

            movs = query_all(
                """
                SELECT sucursal_id, tipo, cantidad
                FROM movimientos_inventario
                WHERE referencia_tipo = 'TRASPASO' AND referencia_id = %s
                ORDER BY id ASC
                """,
                (traspaso_id,),
            )
            assert len(movs) == 2
            assert movs[0]["sucursal_id"] == 1 and movs[0]["tipo"] == "SALIDA_TRASPASO" and movs[0]["cantidad"] == 5
            assert movs[1]["sucursal_id"] == 3 and movs[1]["tipo"] == "ENTRADA_TRASPASO" and movs[1]["cantidad"] == 5
    finally:
        if traspaso_id is not None:
            _limpiar_traspaso(app, traspaso_id, folios_orig)


def test_2_recepcion_con_diferencia_suc01_a_suc02(app, client):
    folios_orig = _snapshot_folios_traspaso(app)
    with app.app_context():
        lote_orig = query_one(
            "SELECT id, numero_lote FROM lotes WHERE sucursal_id = 1 AND producto_id = 3 AND numero_lote = 'LSUC01-003-A'"
        )

    traspaso_id = None
    try:
        assert _login(client, "almacen1").status_code == 302
        csrf_new = _extraer_csrf(client.get("/traspasos/nuevo?modo=envio").get_data(as_text=True))
        assert client.post(
            "/traspasos/nuevo",
            data={
                "csrf_token": csrf_new,
                "modo": "envio",
                "otra_sucursal_id": "2",
                "lote_origen_id": [str(lote_orig["id"])],
                "cantidad_envio": ["5"],
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            traspaso_id = query_one("SELECT id FROM traspasos ORDER BY id DESC LIMIT 1")["id"]
            det = query_one("SELECT id FROM traspasos_detalle WHERE traspaso_id = %s", (traspaso_id,))

        csrf_env = _extraer_csrf(client.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_env,
                f"lote_origen_{det['id']}": str(lote_orig["id"]),
                f"cantidad_enviada_{det['id']}": "5",
            },
            follow_redirects=False,
        ).status_code == 302

        # almacen2 recibe solo 4 con motivo -> estado CON_DIFERENCIA y destino suma 4
        client_a2 = app.test_client()
        assert _login(client_a2, "almacen2").status_code == 302
        csrf_a2 = _extraer_csrf(client_a2.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_a2.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a2,
                f"cantidad_recibida_{det['id']}": "4",
                f"motivo_diferencia_{det['id']}": "1 pieza dañada en traslado",
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            tr_fin = query_one("SELECT estado FROM traspasos WHERE id = %s", (traspaso_id,))
            assert tr_fin["estado"] == "CON_DIFERENCIA"
            det_fin = query_one("SELECT lote_destino_id, cantidad_recibida, motivo_diferencia FROM traspasos_detalle WHERE id = %s", (det["id"],))
            assert det_fin["cantidad_recibida"] == 4
            assert det_fin["motivo_diferencia"] == "1 pieza dañada en traslado"
            lote_dest = query_one("SELECT cantidad_actual FROM lotes WHERE id = %s", (det_fin["lote_destino_id"],))
            assert lote_dest["cantidad_actual"] == 4
    finally:
        if traspaso_id is not None:
            _limpiar_traspaso(app, traspaso_id, folios_orig)


def test_3_solicitud_abastecimiento_suc03_a_suc01(app, client):
    folios_orig = _snapshot_folios_traspaso(app)
    with app.app_context():
        lote_s1 = query_one(
            "SELECT id FROM lotes WHERE sucursal_id = 1 AND producto_id = 1 AND numero_lote = 'LSUC01-001-A'"
        )

    traspaso_id = None
    try:
        # 1) almacen3 (SUC03) solicita 6 unidades de Tempra 500 mg a SUC01
        assert _login(client, "almacen3").status_code == 302
        csrf_sol = _extraer_csrf(client.get("/traspasos/nuevo?modo=solicitud").get_data(as_text=True))
        assert client.post(
            "/traspasos/nuevo",
            data={
                "csrf_token": csrf_sol,
                "modo": "solicitud",
                "otra_sucursal_id": "1",
                "observaciones": "Reposicion urgente SUC03",
                "producto_id": ["1"],
                "cantidad_solicitada": ["6"],
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            tr = query_one("SELECT id, estado, es_solicitud FROM traspasos ORDER BY id DESC LIMIT 1")
            assert tr["estado"] == "SOLICITADO" and tr["es_solicitud"] == 1
            traspaso_id = tr["id"]
            det = query_one("SELECT id FROM traspasos_detalle WHERE traspaso_id = %s", (traspaso_id,))

        # 2) gerente1 (SUC01) aprueba y envia seleccionando lote LSUC01-001-A
        client_g1 = app.test_client()
        assert _login(client_g1, "gerente1").status_code == 302
        csrf_g1 = _extraer_csrf(client_g1.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_g1.post(
            f"/traspasos/{traspaso_id}/aprobar",
            data={"csrf_token": csrf_g1},
            follow_redirects=False,
        ).status_code == 302

        csrf_g1_env = _extraer_csrf(client_g1.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_g1.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_g1_env,
                f"lote_origen_{det['id']}": str(lote_s1["id"]),
                f"cantidad_enviada_{det['id']}": "6",
            },
            follow_redirects=False,
        ).status_code == 302

        # 3) almacen3 recibe (RECIBIDO)
        csrf_a3 = _extraer_csrf(client.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a3,
                f"cantidad_recibida_{det['id']}": "6",
                f"motivo_diferencia_{det['id']}": "",
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            assert query_one("SELECT estado FROM traspasos WHERE id = %s", (traspaso_id,))["estado"] == "RECIBIDO"
    finally:
        if traspaso_id is not None:
            _limpiar_traspaso(app, traspaso_id, folios_orig)


def test_4_controlados_doble_autorizacion_farmaceuticos_y_libros(app, client):
    folios_orig = _snapshot_folios_traspaso(app)
    with app.app_context():
        lote_ctrl = query_one(
            "SELECT id FROM lotes WHERE sucursal_id = 1 AND producto_id = 38 AND numero_lote = 'LSUC01-038-A'"
        )
        farma1_id = query_one("SELECT id FROM usuarios WHERE username = 'farma1'")["id"]
        farma2_id = query_one("SELECT id FROM usuarios WHERE username = 'farma2'")["id"]

    traspaso_id = None
    try:
        # 1) almacen1 crea traspaso de Clonazepam GI 2 mg (CONTROLADO_G2) de SUC01 a SUC02
        assert _login(client, "almacen1").status_code == 302
        csrf_new = _extraer_csrf(client.get("/traspasos/nuevo?modo=envio").get_data(as_text=True))
        assert client.post(
            "/traspasos/nuevo",
            data={
                "csrf_token": csrf_new,
                "modo": "envio",
                "otra_sucursal_id": "2",
                "lote_origen_id": [str(lote_ctrl["id"])],
                "cantidad_envio": ["3"],
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            tr = query_one("SELECT id, contiene_controlados FROM traspasos ORDER BY id DESC LIMIT 1")
            assert tr["contiene_controlados"] == 1
            traspaso_id = tr["id"]
            det = query_one("SELECT id FROM traspasos_detalle WHERE traspaso_id = %s", (traspaso_id,))

        # 2) Intentar enviar SIN autorizacion de farma1 -> bloqueado (403)
        csrf_a1 = _extraer_csrf(client.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        resp_block_env = client.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_a1,
                f"lote_origen_{det['id']}": str(lote_ctrl["id"]),
                f"cantidad_enviada_{det['id']}": "3",
            },
            follow_redirects=False,
        )
        assert resp_block_env.status_code == 403

        # 3) farma1 autoriza salida -> almacen1 envia -> SALIDA_TRASPASO en libro_controlados SUC01
        client_f1 = app.test_client()
        assert _login(client_f1, "farma1").status_code == 302
        csrf_f1 = _extraer_csrf(client_f1.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_f1.post(
            f"/traspasos/{traspaso_id}/autorizar-controlado",
            data={"csrf_token": csrf_f1, "lado": "origen"},
            follow_redirects=False,
        ).status_code == 302

        assert client.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_a1,
                f"lote_origen_{det['id']}": str(lote_ctrl["id"]),
                f"cantidad_enviada_{det['id']}": "3",
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            lc_sal = query_one(
                """
                SELECT sucursal_id, tipo_movimiento, cantidad, responsable_sanitario_id
                FROM libro_controlados
                WHERE traspaso_id = %s AND tipo_movimiento = 'SALIDA_TRASPASO'
                """,
                (traspaso_id,),
            )
            assert lc_sal is not None
            assert lc_sal["sucursal_id"] == 1
            assert lc_sal["cantidad"] == 3
            assert lc_sal["responsable_sanitario_id"] == farma1_id

        # 4) Intentar recibir en SUC02 SIN autorizacion de farma2 -> bloqueado (403)
        client_a2 = app.test_client()
        assert _login(client_a2, "almacen2").status_code == 302
        csrf_a2 = _extraer_csrf(client_a2.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        resp_block_rec = client_a2.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a2,
                f"cantidad_recibida_{det['id']}": "3",
                f"motivo_diferencia_{det['id']}": "",
            },
            follow_redirects=False,
        )
        assert resp_block_rec.status_code == 403

        # 5) farma2 autoriza recepcion -> almacen2 recibe -> ENTRADA_TRASPASO en libro_controlados SUC02
        client_f2 = app.test_client()
        assert _login(client_f2, "farma2").status_code == 302
        csrf_f2 = _extraer_csrf(client_f2.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_f2.post(
            f"/traspasos/{traspaso_id}/autorizar-controlado",
            data={"csrf_token": csrf_f2, "lado": "destino"},
            follow_redirects=False,
        ).status_code == 302

        assert client_a2.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a2,
                f"cantidad_recibida_{det['id']}": "3",
                f"motivo_diferencia_{det['id']}": "",
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            lc_ent = query_one(
                """
                SELECT sucursal_id, tipo_movimiento, cantidad, responsable_sanitario_id
                FROM libro_controlados
                WHERE traspaso_id = %s AND tipo_movimiento = 'ENTRADA_TRASPASO'
                """,
                (traspaso_id,),
            )
            assert lc_ent is not None
            assert lc_ent["sucursal_id"] == 2
            assert lc_ent["cantidad"] == 3
            assert lc_ent["responsable_sanitario_id"] == farma2_id
    finally:
        if traspaso_id is not None:
            _limpiar_traspaso(app, traspaso_id, folios_orig)


def test_5_aislamiento_almacen2_y_403_cajero1(app, client):
    # 1) cajero1 recibe 403 en /traspasos y /traspasos/nuevo
    assert _login(client, "cajero1").status_code == 302
    assert client.get("/traspasos").status_code == 403
    assert client.get("/traspasos/nuevo").status_code == 403

    # 2) almacen1 crea y envia traspaso hacia SUC03; almacen2 (SUC02) recibe 403 al intentar verlo o recibirlo
    folios_orig = _snapshot_folios_traspaso(app)
    with app.app_context():
        lote_s1 = query_one(
            "SELECT id FROM lotes WHERE sucursal_id = 1 AND producto_id = 1 AND numero_lote = 'LSUC01-001-A'"
        )

    traspaso_id = None
    try:
        client_a1 = app.test_client()
        assert _login(client_a1, "almacen1").status_code == 302
        csrf_a1 = _extraer_csrf(client_a1.get("/traspasos/nuevo?modo=envio").get_data(as_text=True))
        assert client_a1.post(
            "/traspasos/nuevo",
            data={
                "csrf_token": csrf_a1,
                "modo": "envio",
                "otra_sucursal_id": "3",
                "lote_origen_id": [str(lote_s1["id"])],
                "cantidad_envio": ["2"],
            },
            follow_redirects=False,
        ).status_code == 302

        with app.app_context():
            traspaso_id = query_one("SELECT id FROM traspasos ORDER BY id DESC LIMIT 1")["id"]
            det = query_one("SELECT id FROM traspasos_detalle WHERE traspaso_id = %s", (traspaso_id,))

        csrf_env = _extraer_csrf(client_a1.get(f"/traspasos/{traspaso_id}").get_data(as_text=True))
        assert client_a1.post(
            f"/traspasos/{traspaso_id}/enviar",
            data={
                "csrf_token": csrf_env,
                f"lote_origen_{det['id']}": str(lote_s1["id"]),
                f"cantidad_enviada_{det['id']}": "2",
            },
            follow_redirects=False,
        ).status_code == 302

        client_a2 = app.test_client()
        assert _login(client_a2, "almacen2").status_code == 302
        assert client_a2.get(f"/traspasos/{traspaso_id}").status_code == 403

        csrf_a2 = _extraer_csrf(client_a2.get("/traspasos").get_data(as_text=True))
        resp_403 = client_a2.post(
            f"/traspasos/{traspaso_id}/recibir",
            data={
                "csrf_token": csrf_a2,
                f"cantidad_recibida_{det['id']}": "2",
            },
            follow_redirects=False,
        )
        assert resp_403.status_code == 403
    finally:
        if traspaso_id is not None:
            _limpiar_traspaso(app, traspaso_id, folios_orig)
