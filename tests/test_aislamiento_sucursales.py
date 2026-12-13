import re
import pytest

from app import create_app
from app.db import execute, query_all, query_one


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


def test_1_gerente1_no_puede_cambiar_a_suc02_por_post(client):
    resp_login = _login(client, "gerente1")
    assert resp_login.status_code == 302

    # Obtener un csrf_token valido desde el dashboard de gerente1
    resp_dash = client.get("/")
    assert resp_dash.status_code == 200
    csrf_token = _extraer_csrf(resp_dash.get_data(as_text=True))

    # Intentar cambiar de SUC01 a SUC02 via POST /sucursales/seleccionar
    resp_switch = client.post(
        "/sucursales/seleccionar",
        data={"csrf_token": csrf_token, "sucursal_id": "2"},
        follow_redirects=False,
    )
    assert resp_switch.status_code == 403

    # Confirmar que su sesion sigue estrictamente fijada en SUC01
    with client.session_transaction() as sess:
        assert sess["sucursal_activa_id"] == 1


def test_2_gerente1_aislado_de_cajero2_y_bitacora_suc02(app, client):
    # Generar al menos un evento en bitacora para SUC02 usando gerente2
    client_g2 = app.test_client()
    assert _login(client_g2, "gerente2").status_code == 302

    with app.app_context():
        cajero2 = query_one(
            "SELECT id, sucursal_id FROM usuarios WHERE username = 'cajero2' LIMIT 1"
        )
        assert cajero2 is not None and cajero2["sucursal_id"] == 2

    # Iniciar sesion como gerente1 (SUC01)
    assert _login(client, "gerente1").status_code == 302

    # 1) Intentar abrir formulario de edicion de cajero2 (SUC02) -> 403
    resp_edit_get = client.get(f"/usuarios/{cajero2['id']}/editar")
    assert resp_edit_get.status_code == 403

    # 2) Intentar POST de edicion sobre cajero2 (SUC02) -> 403
    resp_dash = client.get("/")
    csrf_token = _extraer_csrf(resp_dash.get_data(as_text=True))
    resp_edit_post = client.post(
        f"/usuarios/{cajero2['id']}/editar",
        data={
            "csrf_token": csrf_token,
            "nombre_completo": "Intento Invalido",
            "username": "cajero2",
            "email": "cajero2@saludmx.com",
            "rol_id": "5",
            "sucursal_id": "2",
        },
    )
    assert resp_edit_post.status_code == 403

    # 3) Listado /usuarios solo debe incluir SUC01 y nunca cajero2
    resp_usuarios = client.get("/usuarios")
    assert resp_usuarios.status_code == 200
    html_usuarios = resp_usuarios.get_data(as_text=True)
    assert "cajero1" in html_usuarios
    assert "cajero2" not in html_usuarios

    # 4) Manipular ?sucursal_id=2 en /usuarios o /bitacora -> 403
    assert client.get("/usuarios?sucursal_id=2").status_code == 403
    assert client.get("/bitacora?sucursal_id=2").status_code == 403

    # 5) /bitacora de gerente1 no muestra ningun registro de SUC02
    resp_bitacora = client.get("/bitacora")
    assert resp_bitacora.status_code == 200
    html_bitacora = resp_bitacora.get_data(as_text=True)
    assert "SUC02" not in html_bitacora
    assert "gerente2" not in html_bitacora


def test_3_cajero1_recibe_403_en_sucursales_y_usuarios(client):
    assert _login(client, "cajero1").status_code == 302

    assert client.get("/sucursales").status_code == 403
    assert client.get("/sucursales/nueva").status_code == 403
    assert client.get("/sucursales/seleccionar").status_code == 403
    assert client.get("/usuarios").status_code == 403
    assert client.get("/usuarios/nuevo").status_code == 403


def test_4_dueno_cambia_sucursal_de_suc01_a_suc02(app, client):
    resp_login = _login(client, "dueno")
    assert resp_login.status_code == 302
    assert "/sucursales/seleccionar" in resp_login.headers["Location"]

    # Al iniciar sesion como dueno, sucursal inicial es SUC01 (id=1)
    with client.session_transaction() as sess:
        assert sess["sucursal_activa_id"] == 1

    # Abrir selector y cambiar a SUC02 (id=2)
    resp_sel_get = client.get("/sucursales/seleccionar")
    assert resp_sel_get.status_code == 200
    csrf_token = _extraer_csrf(resp_sel_get.get_data(as_text=True))

    resp_sel_post = client.post(
        "/sucursales/seleccionar",
        data={"csrf_token": csrf_token, "sucursal_id": "2"},
        follow_redirects=False,
    )
    assert resp_sel_post.status_code == 302

    with client.session_transaction() as sess:
        assert sess["sucursal_activa_id"] == 2

    # Confirmar que el dashboard refleja SUC02 y la bitacora registro el cambio
    resp_dash = client.get("/")
    assert resp_dash.status_code == 200
    assert "SUC02" in resp_dash.get_data(as_text=True)

    with app.app_context():
        ultimo_cambio = query_one(
            """
            SELECT sucursal_id, modulo, accion
            FROM bitacora_auditoria
            WHERE modulo = 'SUCURSALES' AND accion = 'CAMBIO_SUCURSAL'
            ORDER BY id DESC
            LIMIT 1
            """
        )
        assert ultimo_cambio is not None
        assert ultimo_cambio["sucursal_id"] == 2


def test_5_gerente1_no_puede_asignar_rol_matriz_ni_otra_sucursal(client):
    assert _login(client, "gerente1").status_code == 302
    resp_form = client.get("/usuarios/nuevo")
    assert resp_form.status_code == 200
    csrf_token = _extraer_csrf(resp_form.get_data(as_text=True))

    # Intentar crear un usuario con rol DUENO (id=1)
    resp_rol = client.post(
        "/usuarios/nuevo",
        data={
            "csrf_token": csrf_token,
            "nombre_completo": "Usuario No Permitido",
            "username": "hack_dueno",
            "email": "hack_dueno@saludmx.com",
            "rol_id": "1",
            "sucursal_id": "1",
            "password": "Password123!",
        },
    )
    assert resp_rol.status_code == 403

    # Intentar crear un cajero en SUC02 manipulando sucursal_id
    resp_suc = client.post(
        "/usuarios/nuevo",
        data={
            "csrf_token": csrf_token,
            "nombre_completo": "Usuario Otra Sucursal",
            "username": "hack_suc02",
            "email": "hack_suc02@saludmx.com",
            "rol_id": "5",
            "sucursal_id": "2",
            "password": "Password123!",
        },
    )
    assert resp_suc.status_code == 403


def test_6_crear_sucursal_inicializa_seis_folios_y_toggle(app, client):
    assert _login(client, "dueno").status_code == 302
    resp_form = client.get("/sucursales/nueva")
    assert resp_form.status_code == 200
    csrf_token = _extraer_csrf(resp_form.get_data(as_text=True))

    clave_prueba = "SUCTST"
    sucursal_creada_id = None
    try:
        resp_create = client.post(
            "/sucursales/nueva",
            data={
                "csrf_token": csrf_token,
                "clave": clave_prueba,
                "nombre": "Farmacia Prueba Temporal",
                "direccion": "Calle Pruebas 100",
                "telefono": "722-000-0099",
                "responsable_sanitario": "Q.F.B. Prueba",
                "cedula_responsable": "9999999",
                "aviso_funcionamiento": "AF-TEST-0001",
            },
            follow_redirects=False,
        )
        assert resp_create.status_code == 302

        with app.app_context():
            suc = query_one(
                "SELECT id, activa FROM sucursales WHERE clave = %s LIMIT 1",
                (clave_prueba,),
            )
            assert suc is not None and suc["activa"] == 1
            sucursal_creada_id = suc["id"]

            folios = query_all(
                "SELECT tipo_documento, ultimo_numero FROM folios_consecutivos WHERE sucursal_id = %s",
                (sucursal_creada_id,),
            )
            assert len(folios) == 6
            assert all(f["ultimo_numero"] == 0 for f in folios)

        # Probar baja logica (toggle)
        resp_list = client.get("/sucursales")
        csrf_toggle = _extraer_csrf(resp_list.get_data(as_text=True))
        resp_toggle = client.post(
            f"/sucursales/{sucursal_creada_id}/toggle",
            data={"csrf_token": csrf_toggle},
            follow_redirects=False,
        )
        assert resp_toggle.status_code == 302

        with app.app_context():
            suc_after = query_one(
                "SELECT activa FROM sucursales WHERE id = %s LIMIT 1",
                (sucursal_creada_id,),
            )
            assert suc_after["activa"] == 0
    finally:
        if sucursal_creada_id is not None:
            with app.app_context():
                execute(
                    "DELETE FROM bitacora_auditoria WHERE sucursal_id = %s",
                    (sucursal_creada_id,),
                )
                execute(
                    "DELETE FROM folios_consecutivos WHERE sucursal_id = %s",
                    (sucursal_creada_id,),
                )
                execute(
                    "DELETE FROM sucursales WHERE id = %s",
                    (sucursal_creada_id,),
                )
