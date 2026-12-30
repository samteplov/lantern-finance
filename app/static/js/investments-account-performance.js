(function () {
    function initInvestmentAccountPerformanceChart(accountPerformanceData) {
        const accountPerformanceCtx = document.getElementById("accountPerformanceChart");
        if (!accountPerformanceCtx || !accountPerformanceData || !Array.isArray(accountPerformanceData.series)) {
            return;
        }

        const accountSeries = accountPerformanceData.series.map((series) => ({
            ...series,
            points: [...series.points].sort((a, b) => a.x.localeCompare(b.x)),
        }));
        const toggles = Array.from(document.querySelectorAll(".account-performance-toggle"));
        const selectAllButton = document.getElementById("accountPerformanceSelectAll");
        const selectNoneButton = document.getElementById("accountPerformanceSelectNone");
        const summaryNode = document.getElementById("accountPerformanceSelectionSummary");

        const getSelectedIndexes = () =>
            toggles
                .filter((checkbox) => checkbox.checked)
                .map((checkbox) => Number(checkbox.dataset.datasetIndex));

        const updateSelectionSummary = () => {
            if (!summaryNode) {
                return;
            }
            const selectedCount = toggles.filter((checkbox) => checkbox.checked).length;
            summaryNode.textContent = `${selectedCount}/${toggles.length} selected`;
        };

        const buildAggregatePoints = (selectedIndexes) => {
            if (!selectedIndexes.length) {
                return [];
            }

            const allDates = new Set();
            selectedIndexes.forEach((seriesIndex) => {
                accountSeries[seriesIndex].points.forEach((point) => allDates.add(point.x));
            });
            const orderedDates = Array.from(allDates).sort();

            const cursors = accountSeries.map(() => 0);
            const latestValues = accountSeries.map(() => null);
            const totalPoints = [];

            orderedDates.forEach((currentDate) => {
                let total = 0;
                let hasValue = false;

                selectedIndexes.forEach((seriesIndex) => {
                    const points = accountSeries[seriesIndex].points;
                    while (
                        cursors[seriesIndex] < points.length &&
                        points[cursors[seriesIndex]].x <= currentDate
                    ) {
                        latestValues[seriesIndex] = Number(points[cursors[seriesIndex]].y);
                        cursors[seriesIndex] += 1;
                    }
                    if (latestValues[seriesIndex] !== null) {
                        total += latestValues[seriesIndex];
                        hasValue = true;
                    }
                });

                if (hasValue) {
                    totalPoints.push({ x: currentDate, y: total });
                }
            });

            return totalPoints;
        };

        const selectedIndexes = getSelectedIndexes();
        const initialPoints = buildAggregatePoints(selectedIndexes);
        const initialLabel =
            selectedIndexes.length === 0
                ? "No Accounts Selected"
                : selectedIndexes.length === 1
                ? accountSeries[selectedIndexes[0]].label
                : "Selected Accounts Total";

        const accountPerformanceChart = new Chart(accountPerformanceCtx, {
            type: "line",
            data: {
                datasets: [
                    {
                        label: initialLabel,
                        data: initialPoints,
                        borderColor: window.LanternColors.primary,
                        backgroundColor: window.LanternColors.fill(window.LanternColors.primary, 0.2),
                        borderWidth: 3,
                        pointRadius: 2,
                        pointHoverRadius: 4,
                        tension: 0.2,
                        spanGaps: true,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: {
                    mode: "index",
                    intersect: false,
                },
                plugins: {
                    legend: { display: false },
                    // UI-27: a dollar amount, not a raw number.
                    tooltip: {
                        callbacks: {
                            label: (ctx) =>
                                `${ctx.dataset.label}: ${
                                    window.ChartFormat
                                        ? window.ChartFormat.formatMoney(ctx.parsed.y)
                                        : ctx.parsed.y
                                }`,
                        },
                    },
                },
                scales: {
                    x: {
                        type: "time",
                        time: {
                            unit: "month",
                            tooltipFormat: "MMM d, yyyy",
                        },
                    },
                    y: {
                        ticks: {
                            callback: function (value) {
                                return "$" + Number(value).toLocaleString();
                            },
                        },
                    },
                },
            },
        });

        toggles.forEach((checkbox) => {
            checkbox.addEventListener("change", () => {
                const updatedIndexes = getSelectedIndexes();
                const updatedPoints = buildAggregatePoints(updatedIndexes);
                const updatedLabel =
                    updatedIndexes.length === 0
                        ? "No Accounts Selected"
                        : updatedIndexes.length === 1
                        ? accountSeries[updatedIndexes[0]].label
                        : "Selected Accounts Total";

                accountPerformanceChart.data.datasets[0].label = updatedLabel;
                accountPerformanceChart.data.datasets[0].data = updatedPoints;
                accountPerformanceChart.update();
                updateSelectionSummary();
            });
        });

        if (selectAllButton) {
            selectAllButton.addEventListener("click", () => {
                toggles.forEach((checkbox) => {
                    checkbox.checked = true;
                });
                const updatedIndexes = getSelectedIndexes();
                accountPerformanceChart.data.datasets[0].label = "Selected Accounts Total";
                accountPerformanceChart.data.datasets[0].data = buildAggregatePoints(updatedIndexes);
                accountPerformanceChart.update();
                updateSelectionSummary();
            });
        }

        if (selectNoneButton) {
            selectNoneButton.addEventListener("click", () => {
                toggles.forEach((checkbox) => {
                    checkbox.checked = false;
                });
                accountPerformanceChart.data.datasets[0].label = "No Accounts Selected";
                accountPerformanceChart.data.datasets[0].data = [];
                accountPerformanceChart.update();
                updateSelectionSummary();
            });
        }

        updateSelectionSummary();
    }

    window.initInvestmentAccountPerformanceChart = initInvestmentAccountPerformanceChart;
})();
