(function () {
    "use strict";

    const dataEl = document.getElementById("dashboard-chart-data");
    if (!dataEl || typeof Chart === "undefined") {
        return;
    }

    let payload;
    try {
        payload = JSON.parse(dataEl.textContent);
    } catch (_err) {
        return;
    }

    let chartVentas = null;
    let chartTop5 = null;

    function getTokens() {
        const styles = getComputedStyle(document.documentElement);
        return {
            primary: styles.getPropertyValue("--chart-primary").trim() || "#0f766e",
            primaryFill: styles.getPropertyValue("--chart-primary-fill").trim() || "rgba(15, 118, 110, 0.78)",
            info: styles.getPropertyValue("--chart-info").trim() || "#2563eb",
            infoFill: styles.getPropertyValue("--chart-info-fill").trim() || "rgba(37, 99, 235, 0.78)",
            grid: styles.getPropertyValue("--chart-grid").trim() || "rgba(148, 163, 184, 0.25)",
            text: styles.getPropertyValue("--chart-text").trim() || "#475569",
        };
    }

    function renderCharts() {
        const t = getTokens();
        if (chartVentas) {
            chartVentas.destroy();
            chartVentas = null;
        }
        if (chartTop5) {
            chartTop5.destroy();
            chartTop5 = null;
        }

        const ventasCanvas = document.getElementById("chart-ventas-dias");
        if (ventasCanvas && payload.ventas) {
            chartVentas = new Chart(ventasCanvas, {
                type: "bar",
                data: {
                    labels: payload.ventas.labels || [],
                    datasets: [
                        {
                            label: "Ventas (MXN)",
                            data: payload.ventas.values || [],
                            backgroundColor: t.primaryFill,
                            borderColor: t.primary,
                            borderWidth: 1,
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => " $" + Number(ctx.parsed.y || 0).toFixed(2),
                            },
                        },
                    },
                    scales: {
                        x: {
                            ticks: { color: t.text },
                            grid: { display: false },
                        },
                        y: {
                            beginAtZero: true,
                            ticks: { color: t.text },
                            grid: { color: t.grid },
                        },
                    },
                },
            });
        }

        const top5Canvas = document.getElementById("chart-top5-productos");
        if (top5Canvas && payload.top5) {
            const labels = payload.top5.labels && payload.top5.labels.length ? payload.top5.labels : ["Sin datos"];
            const values = payload.top5.values && payload.top5.values.length ? payload.top5.values : [0];
            chartTop5 = new Chart(top5Canvas, {
                type: "bar",
                data: {
                    labels: labels,
                    datasets: [
                        {
                            label: "Unidades vendidas",
                            data: values,
                            backgroundColor: t.infoFill,
                            borderColor: t.info,
                            borderWidth: 1,
                            borderRadius: 6,
                        },
                    ],
                },
                options: {
                    indexAxis: "y",
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                    },
                    scales: {
                        x: {
                            beginAtZero: true,
                            ticks: { precision: 0, color: t.text },
                            grid: { color: t.grid },
                        },
                        y: {
                            ticks: { color: t.text },
                            grid: { display: false },
                        },
                    },
                },
            });
        }
    }

    renderCharts();
    window.addEventListener("farmacia:themechange", renderCharts);
})();
