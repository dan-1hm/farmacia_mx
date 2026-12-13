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

    const ventasCanvas = document.getElementById("chart-ventas-dias");
    if (ventasCanvas && payload.ventas) {
        new Chart(ventasCanvas, {
            type: "bar",
            data: {
                labels: payload.ventas.labels || [],
                datasets: [
                    {
                        label: "Ventas (MXN)",
                        data: payload.ventas.values || [],
                        backgroundColor: "rgba(15, 118, 110, 0.78)",
                        borderColor: "#0f766e",
                        borderWidth: 1,
                        borderRadius: 4,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                },
                scales: {
                    y: {
                        beginAtZero: true,
                    },
                },
            },
        });
    }

    const top5Canvas = document.getElementById("chart-top5-productos");
    if (top5Canvas && payload.top5) {
        const labels = payload.top5.labels && payload.top5.labels.length ? payload.top5.labels : ["Sin datos"];
        const values = payload.top5.values && payload.top5.values.length ? payload.top5.values : [0];
        new Chart(top5Canvas, {
            type: "bar",
            data: {
                labels: labels,
                datasets: [
                    {
                        label: "Unidades vendidas",
                        data: values,
                        backgroundColor: "rgba(23, 92, 211, 0.78)",
                        borderColor: "#175cd3",
                        borderWidth: 1,
                        borderRadius: 4,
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
                        ticks: { precision: 0 },
                    },
                },
            },
        });
    }
})();
