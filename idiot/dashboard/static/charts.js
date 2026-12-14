"use strict";

// Chart.js setup shared by the Spending and Moderation pages.
window.Charts = (() => {
  const CARD = "#2a2d33";
  const TEXT = "#e6e7e9";
  const MUTED = "#9a9ea6";
  const GRID = "rgba(54, 58, 65, 0.5)";

  Chart.defaults.font.family = '"Inter", system-ui, sans-serif';
  Chart.defaults.color = MUTED;

  // Only the top non-empty segment of a stack gets rounded corners.
  function topRadius(context) {
    const { dataIndex, datasetIndex, chart } = context;
    const datasets = chart.data.datasets;
    if (!datasets[datasetIndex].data[dataIndex]) return 0;
    const above = datasets.slice(datasetIndex + 1).some((d) => d.data[dataIndex] > 0);
    return above ? 0 : { topLeft: 4, topRight: 4 };
  }

  function valueAxis(format) {
    return {
      beginAtZero: true,
      border: { display: false },
      grid: { color: GRID },
      ticks: { color: MUTED, maxTicksLimit: 5, callback: format },
    };
  }

  function cell(tag, text) {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  }

  return {
    dayLabel(day) {
      const [year, month, date] = day.split("-").map(Number);
      return new Date(year, month - 1, date).toLocaleDateString([], { month: "short", day: "numeric" });
    },

    // series: [{key, label, color}], in the order they stack from the bottom.
    // The tooltip can show more precision than the axis ticks.
    stacked(canvas, series, format, tooltipFormat = format) {
      return new Chart(canvas, {
        type: "bar",
        data: {
          labels: [],
          datasets: series.map((s) => ({
            label: s.label,
            data: [],
            backgroundColor: s.color,
            borderColor: CARD,
            borderWidth: { top: 2 },
            borderSkipped: "start",
            borderRadius: topRadius,
          })),
        },
        options: {
          animation: false,
          maintainAspectRatio: false,
          layout: { padding: { left: 4 } },
          interaction: { mode: "index", intersect: false },
          scales: {
            x: { stacked: true, grid: { display: false }, ticks: { color: MUTED, maxRotation: 0, autoSkipPadding: 12 } },
            y: { stacked: true, ...valueAxis(format) },
          },
          plugins: {
            legend: {
              position: "top",
              align: "end",
              labels: { color: TEXT, boxWidth: 10, boxHeight: 10, useBorderRadius: true, borderRadius: 2 },
            },
            tooltip: {
              callbacks: {
                label: (item) => ` ${item.dataset.label}: ${tooltipFormat(item.parsed.y)}`,
                footer: (items) => `Total: ${tooltipFormat(items.reduce((sum, item) => sum + item.parsed.y, 0))}`,
              },
            },
          },
        },
      });
    },

    // One series as horizontal bars, biggest at the top.
    bars(canvas, label, color, format) {
      return new Chart(canvas, {
        type: "bar",
        data: { labels: [], datasets: [{ label, data: [], backgroundColor: color, borderRadius: 4, borderSkipped: "start" }] },
        options: {
          animation: false,
          maintainAspectRatio: false,
          indexAxis: "y",
          scales: {
            x: valueAxis(format),
            y: { grid: { display: false }, ticks: { color: TEXT } },
          },
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: (item) => ` ${format(item.parsed.x)}` } },
          },
        },
      });
    },

    update(chart, labels, entries, series) {
      chart.data.labels = labels;
      series.forEach((s, i) => {
        chart.data.datasets[i].data = entries.map((entry) => entry[s.key]);
      });
      chart.update("none");
    },

    table(table, labels, entries, series, format) {
      const head = document.createElement("tr");
      const columns = series.length > 1 ? [...series.map((s) => s.label), "Total"] : series.map((s) => s.label);
      for (const title of ["", ...columns]) head.append(cell("th", title));
      const rows = entries.map((entry, i) => {
        const row = document.createElement("tr");
        row.append(cell("th", labels[i]));
        for (const s of series) row.append(cell("td", format(entry[s.key])));
        if (series.length > 1) row.append(cell("td", format(series.reduce((sum, s) => sum + entry[s.key], 0))));
        return row;
      });
      table.replaceChildren(head, ...rows);
    },
  };
})();
