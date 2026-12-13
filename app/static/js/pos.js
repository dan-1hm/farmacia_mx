(function () {
    "use strict";

    const root = document.getElementById("pos-root");
    if (!root) {
        return;
    }

    const csrfToken = root.dataset.csrfToken;
    const buscarUrl = root.dataset.buscarUrl;
    const venderUrl = root.dataset.venderUrl;
    const alternativasBase = root.dataset.alternativasBase;
    const puedeDescuento = root.dataset.puedeDescuento === "1";
    const esFarmaceutico = root.dataset.esFarmaceutico === "1";

    const buscarInput = document.getElementById("pos-buscar-input");
    const limpiarBtn = document.getElementById("pos-limpiar-btn");
    const resultadosDiv = document.getElementById("pos-resultados");
    const carritoBody = document.getElementById("pos-carrito-body");
    const vaciarBtn = document.getElementById("pos-vaciar-btn");
    const feedbackDiv = document.getElementById("pos-feedback");

    const altPanel = document.getElementById("pos-alternativas-panel");
    const altTitulo = document.getElementById("pos-alt-titulo");
    const altContenido = document.getElementById("pos-alt-contenido");
    const altCerrar = document.getElementById("pos-alt-cerrar");

    const recetaPanel = document.getElementById("pos-receta-panel");
    const recetaAviso = document.getElementById("pos-receta-aviso");
    const controladoBloqueo = document.getElementById("pos-controlado-bloqueo");
    const recetaFechaInput = document.getElementById("receta-fecha");

    const turnoSelect = document.getElementById("pos-turno-select");
    const clienteSelect = document.getElementById("pos-cliente-select");
    const descGlobalInput = document.getElementById("pos-descuento-global");
    const formaPagoSelect = document.getElementById("pos-forma-pago");
    const efectivoGroup = document.getElementById("pos-efectivo-group");
    const montoRecibidoInput = document.getElementById("pos-monto-recibido");
    const cambioEl = document.getElementById("pos-cambio");
    const cobrarBtn = document.getElementById("pos-cobrar-btn");

    const subtotalEl = document.getElementById("pos-subtotal");
    const descuentoEl = document.getElementById("pos-descuento");
    const ivaEl = document.getElementById("pos-iva");
    const totalEl = document.getElementById("pos-total");

    const CONTROLES_RECETA = new Set([
        "RECETA",
        "RECETA_RETENIDA",
        "CONTROLADO_G1",
        "CONTROLADO_G2",
        "CONTROLADO_G3",
    ]);
    const CONTROLES_CONTROLADOS = new Set([
        "CONTROLADO_G1",
        "CONTROLADO_G2",
        "CONTROLADO_G3",
    ]);

    let resultadosActuales = [];
    let carrito = [];
    let debounceTimer = null;
    let totalActual = 0;

    if (recetaFechaInput && !recetaFechaInput.value) {
        recetaFechaInput.value = new Date().toISOString().slice(0, 10);
    }

    function fmtMoney(n) {
        return "$" + Number(n || 0).toFixed(2);
    }

    function mostrarError(msg) {
        if (!msg) {
            feedbackDiv.classList.add("hidden");
            feedbackDiv.textContent = "";
            return;
        }
        feedbackDiv.textContent = msg;
        feedbackDiv.classList.remove("hidden");
    }

    function limpiarBusqueda() {
        buscarInput.value = "";
        resultadosActuales = [];
        resultadosDiv.innerHTML = "";
        resultadosDiv.classList.add("hidden");
        buscarInput.focus();
    }

    function agregarAlCarrito(prod) {
        mostrarError("");
        if (prod.stock_disponible <= 0) {
            mostrarError("Sin stock vigente en esta sucursal para " + prod.nombre_comercial + ".");
            cargarAlternativas(prod.id);
            return;
        }

        const existente = carrito.find((item) => item.id === prod.id);
        if (existente) {
            if (existente.cantidad + 1 > prod.stock_disponible) {
                mostrarError("Stock máximo vigente alcanzado para " + prod.nombre_comercial + " (" + prod.stock_disponible + ").");
                return;
            }
            existente.cantidad += 1;
        } else {
            carrito.push({
                id: prod.id,
                codigo_barras: prod.codigo_barras,
                nombre_comercial: prod.nombre_comercial,
                control_sanitario: prod.control_sanitario,
                precio_unitario: Number(prod.precio_venta_vigente),
                tasa_iva: Number(prod.tasa_iva),
                stock_disponible: Number(prod.stock_disponible),
                cantidad: 1,
                descuento_linea: 0,
            });
        }
        renderCarrito();
        limpiarBusqueda();
    }

    async function cargarAlternativas(productoId) {
        try {
            const resp = await fetch(alternativasBase + productoId);
            if (!resp.ok) {
                return;
            }
            const data = await resp.json();
            altTitulo.textContent = "Alternativas para " + data.producto;

            let html = "";
            if (data.sustitutos && data.sustitutos.length > 0) {
                html += "<h4>Sustitutos en esta sucursal</h4><ul class='alt-list'>";
                data.sustitutos.forEach((s) => {
                    const disp = s.stock_disponible > 0
                        ? "<button type='button' class='btn btn-primary btn-sm pos-add-alt' data-sub='" + encodeURIComponent(JSON.stringify(s)) + "'>Agregar (" + s.stock_disponible + ")</button>"
                        : "<span class='badge badge-danger'>Sin stock</span>";
                    html += "<li><span><strong>" + s.nombre_comercial + "</strong> (" + s.tipo_origen + ") - " + fmtMoney(s.precio_venta_vigente) + "</span>" + disp + "</li>";
                });
                html += "</ul>";
            } else {
                html += "<p class='text-muted'>No hay sustitutos registrados para esta sustancia activa.</p>";
            }

            if (data.otras_sucursales && data.otras_sucursales.length > 0) {
                html += "<h4>Existencias en otras sucursales</h4><ul class='alt-list'>";
                data.otras_sucursales.forEach((o) => {
                    html += "<li><span><strong>" + o.sucursal_clave + "</strong> - " + o.sucursal_nombre + "</span><span class='badge badge-success'>" + o.stock_disponible + " uds</span></li>";
                });
                html += "</ul>";
            } else {
                html += "<p class='text-muted'>Sin stock disponible en otras sucursales.</p>";
            }

            altContenido.innerHTML = html;
            altPanel.classList.remove("hidden");

            altContenido.querySelectorAll(".pos-add-alt").forEach((btn) => {
                btn.addEventListener("click", () => {
                    const sub = JSON.parse(decodeURIComponent(btn.dataset.sub));
                    agregarAlCarrito(sub);
                    altPanel.classList.add("hidden");
                });
            });
        } catch (_err) {
            // Silencioso en caso de fallo de red local
        }
    }

    function renderResultados(items) {
        resultadosActuales = items;
        if (!items.length) {
            resultadosDiv.innerHTML = "<div class='pos-result-empty'>Sin coincidencias en catálogo.</div>";
            resultadosDiv.classList.remove("hidden");
            return;
        }

        const html = items.map((p, idx) => {
            const stockBadge = p.stock_disponible > 0
                ? "<span class='badge badge-success'>" + p.stock_disponible + " uds</span>"
                : "<span class='badge badge-danger'>Agotado</span>";
            const ctrlBadge = p.control_sanitario !== "VENTA_LIBRE"
                ? " <span class='badge badge-warning'>" + p.control_sanitario + "</span>"
                : "";
            const altBtn = p.stock_disponible <= 0
                ? " <button type='button' class='btn btn-outline btn-sm pos-alt-trigger' data-id='" + p.id + "'>Ver sustitutos / sucursales</button>"
                : "";

            return (
                "<div class='pos-result-item' data-idx='" + idx + "'>" +
                "  <div class='pos-result-info'>" +
                "    <strong>" + p.nombre_comercial + "</strong>" + ctrlBadge +
                "    <div class='cell-sub'>" + p.sustancia_activa + " " + p.concentracion + " &middot; " + p.codigo_barras + "</div>" +
                "  </div>" +
                "  <div class='pos-result-meta'>" +
                "    <span class='mono'><strong>" + fmtMoney(p.precio_venta_vigente) + "</strong></span> " +
                stockBadge + altBtn +
                "  </div>" +
                "</div>"
            );
        }).join("");

        resultadosDiv.innerHTML = html;
        resultadosDiv.classList.remove("hidden");

        resultadosDiv.querySelectorAll(".pos-result-item").forEach((row) => {
            row.addEventListener("click", (ev) => {
                if (ev.target.classList.contains("pos-alt-trigger")) {
                    ev.stopPropagation();
                    cargarAlternativas(Number(ev.target.dataset.id));
                    return;
                }
                const prod = resultadosActuales[Number(row.dataset.idx)];
                if (prod) {
                    agregarAlCarrito(prod);
                }
            });
        });
    }

    async function buscarProductos(autoAgregarExacto) {
        const q = buscarInput.value.trim();
        if (!q) {
            resultadosDiv.innerHTML = "";
            resultadosDiv.classList.add("hidden");
            resultadosActuales = [];
            return;
        }
        try {
            const resp = await fetch(buscarUrl + "?q=" + encodeURIComponent(q));
            if (!resp.ok) {
                return;
            }
            const data = await resp.json();
            if (autoAgregarExacto && data.length > 0) {
                const exacto = data.find((p) => p.codigo_barras === q);
                if (exacto) {
                    agregarAlCarrito(exacto);
                    return;
                }
                if (data.length === 1) {
                    agregarAlCarrito(data[0]);
                    return;
                }
            }
            renderResultados(data);
        } catch (_err) {
            mostrarError("No se pudo consultar el catálogo.");
        }
    }

    function recalcularTotales() {
        let subtotal = 0;
        let baseTrasLinea = 0;

        carrito.forEach((item) => {
            const bruto = item.precio_unitario * item.cantidad;
            const descL = puedeDescuento ? Math.min(bruto, Math.max(0, Number(item.descuento_linea || 0))) : 0;
            item.descuento_linea = descL;
            subtotal += bruto;
            baseTrasLinea += (bruto - descL);
        });

        const descGlobal = puedeDescuento && descGlobalInput
            ? Math.min(baseTrasLinea, Math.max(0, Number(descGlobalInput.value || 0)))
            : 0;

        let ivaTotal = 0;
        let descTotal = 0;

        carrito.forEach((item) => {
            const bruto = item.precio_unitario * item.cantidad;
            const baseL = bruto - item.descuento_linea;
            const shareGlobal = baseTrasLinea > 0 ? (descGlobal * (baseL / baseTrasLinea)) : 0;
            const descItem = item.descuento_linea + shareGlobal;
            const baseGravable = bruto - descItem;
            const ivaItem = baseGravable * (item.tasa_iva / 100);
            descTotal += descItem;
            ivaTotal += ivaItem;
        });

        totalActual = Math.round((subtotal - descTotal + ivaTotal) * 100) / 100;

        subtotalEl.textContent = fmtMoney(subtotal);
        descuentoEl.textContent = "-" + fmtMoney(descTotal);
        ivaEl.textContent = fmtMoney(ivaTotal);
        totalEl.textContent = fmtMoney(totalActual);

        actualizarCambio();
        actualizarPanelReceta();
    }

    function actualizarCambio() {
        const esEfectivo = formaPagoSelect.value === "EFECTIVO";
        efectivoGroup.classList.toggle("hidden", !esEfectivo);
        if (!esEfectivo) {
            return;
        }
        const recibido = Number(montoRecibidoInput.value || 0);
        const cambio = Math.max(0, recibido - totalActual);
        cambioEl.textContent = fmtMoney(cambio);
    }

    function actualizarPanelReceta() {
        const requiereReceta = carrito.some((item) => CONTROLES_RECETA.has(item.control_sanitario));
        const tieneRetenida = carrito.some((item) => item.control_sanitario === "RECETA_RETENIDA" || CONTROLES_CONTROLADOS.has(item.control_sanitario));
        const tieneControlado = carrito.some((item) => CONTROLES_CONTROLADOS.has(item.control_sanitario));

        recetaPanel.classList.toggle("hidden", !requiereReceta);
        if (requiereReceta) {
            recetaAviso.textContent = tieneControlado
                ? "Medicamento controlado en carrito: se registrará receta retenida y salida en Libro de Controlados."
                : (tieneRetenida
                    ? "Antibiótico en carrito: se requiere capturar receta médica retenida."
                    : "Medicamento con receta: captura los datos de la receta médica.");
        }
        controladoBloqueo.classList.toggle("hidden", !(tieneControlado && !esFarmaceutico));
    }

    function renderCarrito() {
        if (!carrito.length) {
            const cols = puedeDescuento ? 7 : 6;
            carritoBody.innerHTML =
                "<tr><td colspan='" + cols + "' class='empty-block'>" +
                "<p class='empty-state'>Escanea un código de barras o busca un producto para agregarlo al carrito.</p>" +
                "</td></tr>";
            recalcularTotales();
            return;
        }

        carritoBody.innerHTML = carrito.map((item, idx) => {
            const importe = (item.precio_unitario * item.cantidad) - item.descuento_linea;
            const badge = item.control_sanitario !== "VENTA_LIBRE"
                ? " <span class='badge badge-warning'>" + item.control_sanitario + "</span>"
                : "";
            const descCol = puedeDescuento
                ? "<td class='num'><input type='number' class='table-input table-input-num pos-desc-input' data-idx='" + idx + "' min='0' step='0.01' value='" + item.descuento_linea.toFixed(2) + "'></td>"
                : "";

            return (
                "<tr>" +
                "  <td><strong>" + item.nombre_comercial + "</strong>" + badge + "<div class='cell-sub mono'>" + item.codigo_barras + " (Stock: " + item.stock_disponible + ")</div></td>" +
                "  <td class='num mono'>" + fmtMoney(item.precio_unitario) + "</td>" +
                "  <td class='num mono'>" + item.tasa_iva.toFixed(0) + "%</td>" +
                "  <td class='num'><input type='number' class='table-input table-input-num pos-qty-input' data-idx='" + idx + "' min='1' max='" + item.stock_disponible + "' value='" + item.cantidad + "'></td>" +
                descCol +
                "  <td class='num mono'><strong>" + fmtMoney(importe) + "</strong></td>" +
                "  <td class='num'><button type='button' class='btn btn-outline btn-sm pos-del-btn' data-idx='" + idx + "'>Quitar</button></td>" +
                "</tr>"
            );
        }).join("");

        carritoBody.querySelectorAll(".pos-qty-input").forEach((inp) => {
            inp.addEventListener("change", () => {
                const idx = Number(inp.dataset.idx);
                const val = parseInt(inp.value, 10);
                if (!val || val < 1) {
                    inp.value = carrito[idx].cantidad;
                    return;
                }
                if (val > carrito[idx].stock_disponible) {
                    mostrarError("Stock máximo vigente: " + carrito[idx].stock_disponible);
                    inp.value = carrito[idx].stock_disponible;
                    carrito[idx].cantidad = carrito[idx].stock_disponible;
                } else {
                    carrito[idx].cantidad = val;
                }
                renderCarrito();
            });
        });

        carritoBody.querySelectorAll(".pos-desc-input").forEach((inp) => {
            inp.addEventListener("change", () => {
                const idx = Number(inp.dataset.idx);
                carrito[idx].descuento_linea = Math.max(0, Number(inp.value || 0));
                renderCarrito();
            });
        });

        carritoBody.querySelectorAll(".pos-del-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                carrito.splice(Number(btn.dataset.idx), 1);
                renderCarrito();
            });
        });

        recalcularTotales();
    }

    async function ejecutarCobro() {
        mostrarError("");
        if (!carrito.length) {
            mostrarError("Agrega al menos un producto al carrito.");
            buscarInput.focus();
            return;
        }
        if (!turnoSelect.value) {
            mostrarError("Debes abrir un turno de caja antes de cobrar.");
            return;
        }

        const formaPago = formaPagoSelect.value;
        const payload = {
            turno_caja_id: Number(turnoSelect.value),
            cliente_id: clienteSelect.value ? Number(clienteSelect.value) : null,
            forma_pago: formaPago,
            monto_recibido: formaPago === "EFECTIVO" ? montoRecibidoInput.value : totalActual,
            descuento_global: puedeDescuento && descGlobalInput ? Number(descGlobalInput.value || 0) : 0,
            items: carrito.map((item) => ({
                producto_id: item.id,
                cantidad: item.cantidad,
                descuento_linea: puedeDescuento ? item.descuento_linea : 0,
            })),
        };

        if (!recetaPanel.classList.contains("hidden")) {
            payload.receta = {
                folio_receta: document.getElementById("receta-folio").value.trim(),
                fecha_emision: document.getElementById("receta-fecha").value.trim(),
                nombre_medico: document.getElementById("receta-medico").value.trim(),
                cedula_profesional: document.getElementById("receta-cedula").value.trim(),
                institucion: document.getElementById("receta-institucion").value.trim(),
                nombre_paciente: document.getElementById("receta-paciente").value.trim(),
            };
        }

        cobrarBtn.disabled = true;
        try {
            const resp = await fetch(venderUrl, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken,
                },
                body: JSON.stringify(payload),
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                mostrarError(data.error || "No se pudo completar la venta.");
                cobrarBtn.disabled = false;
                return;
            }
            window.location.href = data.ticket_url;
        } catch (_err) {
            mostrarError("Error de comunicación con el servidor al procesar la venta.");
            cobrarBtn.disabled = false;
        }
    }

    buscarInput.addEventListener("input", () => {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => buscarProductos(false), 180);
    });

    buscarInput.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
            ev.preventDefault();
            clearTimeout(debounceTimer);
            buscarProductos(true);
        } else if (ev.key === "Escape") {
            ev.preventDefault();
            limpiarBusqueda();
        }
    });

    limpiarBtn.addEventListener("click", limpiarBusqueda);
    vaciarBtn.addEventListener("click", () => {
        carrito = [];
        mostrarError("");
        renderCarrito();
        buscarInput.focus();
    });
    altCerrar.addEventListener("click", () => altPanel.classList.add("hidden"));
    formaPagoSelect.addEventListener("change", actualizarCambio);
    montoRecibidoInput.addEventListener("input", actualizarCambio);
    if (descGlobalInput) {
        descGlobalInput.addEventListener("input", recalcularTotales);
    }
    cobrarBtn.addEventListener("click", ejecutarCobro);

    // Atajos globales de teclado
    document.addEventListener("keydown", (ev) => {
        if (ev.key === "F2") {
            ev.preventDefault();
            buscarInput.focus();
            buscarInput.select();
        } else if (ev.key === "F4") {
            ev.preventDefault();
            if (formaPagoSelect.value === "EFECTIVO" && !montoRecibidoInput.value && totalActual > 0) {
                montoRecibidoInput.focus();
                montoRecibidoInput.select();
            } else {
                cobrarBtn.focus();
            }
        } else if (ev.key === "Escape") {
            limpiarBusqueda();
            altPanel.classList.add("hidden");
        }
    });
})();
