/**
 * Chart Configuration Utility
 * Provides reusable chart configuration with dark/light theme support
 * and responsive chart handling.
 */

class ChartConfiguration {
    /**
     * Create a new chart with responsive configuration
     * @param {HTMLCanvasElement|CanvasRenderingContext2D} canvas - Canvas element or context
     * @param {Object} config - Chart configuration object
     * @returns {Chart} Chart.js instance
     */
    static create(canvas, config) {
        // Get the context if a canvas element was passed
        const ctx = canvas.getContext ? canvas.getContext('2d') : canvas;

        // Apply theme colors
        const theme = ChartConfiguration.getTheme();

        // Default chart configuration
        const defaults = {
            responsive: true,
            maintainAspectRatio: false,
            animation: {
                duration: 500,
                easing: 'easeOutQuart'
            },
            interaction: {
                mode: 'index',
                intersect: false
            },
            plugins: {
                legend: {
                    labels: {
                        color: theme.text,
                        font: {
                            family: "'Inter', 'Segoe UI', Arial, sans-serif",
                            size: 12
                        }
                    }
                },
                title: {
                    display: config.title !== undefined,
                    text: config.title,
                    color: theme.text,
                    font: {
                        family: "'Inter', 'Segoe UI', Arial, sans-serif',
                        size: 16,
                        weight: 'bold'
                    }
                },
                tooltip: {
                    backgroundColor: theme.tooltipBg,
                    titleColor: theme.text,
                    bodyColor: theme.text,
                    borderColor: theme.border,
                    borderWidth: 1,
                    padding: 12,
                    displayColors: true,
                    callbacks: {
                        label: function(context) {
                            let label = context.dataset.label || '';
                            if (label) {
                                label += ': ';
                            }
                            if (context.parsed.y !== null) {
                                label += context.parsed.y;
                            }
                            return label;
                        }
                    }
                }
            },
            scales: {
                x: {
                    grid: {
                        color: theme.grid
                    },
                    ticks: {
                        color: theme.text,
                        font: {
                            family: "'Inter', 'Segoe UI', Arial, sans-serif'
                        }
                    },
                    border: {
                        color: theme.border
                    }
                },
                y: {
                    beginAtZero: true,
                    grid: {
                        color: theme.grid
                    },
                    ticks: {
                        color: theme.text,
                        font: {
                            family: "'Inter', 'Segoe UI', Arial, sans-serif'
                        },
                        callback: function(value) {
                            if (value >= 1000000) {
                                return (value / 1000000).toFixed(1) + 'M';
                            } else if (value >= 1000) {
                                return (value / 1000).toFixed(1) + 'k';
                            }
                            return value;
                        }
                    },
                    border: {
                        color: theme.border
                    }
                }
            }
        };

        // Merge defaults with user config
        const fullConfig = {
            type: config.type || 'bar',
            data: {
                labels: config.labels || [],
                datasets: config.datasets || []
            },
            options: {
                ...defaults,
                ...config.options
            }
        };

        // Initialize chart
        const chart = new Chart(ctx, fullConfig);

        // Store reference for theme updates
        chart.theme = theme;

        // Add resize handler for responsiveness
        let resizeTimeout;
        window.addEventListener('resize', () => {
            clearTimeout(resizeTimeout);
            resizeTimeout = setTimeout(() => {
                chart.resize();
                chart.update('none');
            }, 100);
        });

        return chart;
    }

    /**
     * Get current theme configuration
     * @returns {Object} Theme colors
     */
    static getTheme() {
        const isDark = document.documentElement.style.getPropertyValue('--bg-primary')
            .includes('#0f172a');

        return {
            text: isDark ? '#f8fafc' : '#1e293b',
            grid: isDark ? 'rgba(255,255,255,0.05)' : 'rgba(0,0,0,0.05)',
            border: isDark ? '#334155' : '#cbd5e1',
            tooltipBg: isDark ? 'rgba(30,41,59,0.95)' : 'rgba(255,255,255,0.95)'
        };
    }

    /**
     * Update chart theme (call when theme changes)
     * @param {Chart} chart - Chart instance to update
     */
    static updateTheme(chart) {
        const theme = ChartConfiguration.getTheme();
        chart.options.plugins.legend.labels.color = theme.text;
        chart.options.plugins.title.color = theme.text;
        chart.options.plugins.tooltip.backgroundColor = theme.tooltipBg;
        chart.options.scales.x.ticks.color = theme.text;
        chart.options.scales.x.grid.color = theme.grid;
        chart.options.scales.x.border.color = theme.border;
        chart.options.scales.y.ticks.color = theme.text;
        chart.options.scales.y.grid.color = theme.grid;
        chart.options.scales.y.border.color = theme.border;

        // Re-render
        chart.update();
    }

    /**
     * Export chart as image
     * @param {Chart} chart - Chart instance to export
     * @param {string} filename - Output filename
     */
    static exportAsImage(chart, filename = 'chart.png') {
        const link = document.createElement('a');
        link.download = filename;
        link.href = chart.toBase64Image();
        link.click();
    }

    /**
     * Create a bar chart
     * @param {HTMLCanvasElement} canvas - Canvas element
     * @param {Object} data - Chart data
     * @param {Object} options - Additional options
     * @returns {Chart} Chart instance
     */
    static barChart(canvas, data, options = {}) {
        return this.create(canvas, {
            type: 'bar',
            ...data,
            options: {
                responsive: true,
                maintainAspectRatio: false,
                ...options
            }
        });
    }

    /**
     * Create a line chart
     * @param {HTMLCanvasElement} canvas - Canvas element
     * @param {Object} data - Chart data
     * @param {Object} options - Additional options
     * @returns {Chart} Chart instance
     */
    static lineChart(canvas, data, options = {}) {
        return this.create(canvas, {
            type: 'line',
            ...data,
            options: {
                responsive: true,
                maintainAspectRatio: false,
                ...options
            }
        });
    }

    /**
     * Create a doughnut chart
     * @param {HTMLCanvasElement} canvas - Canvas element
     * @param {Object} data - Chart data
     * @param {Object} options - Additional options
     * @returns {Chart} Chart instance
     */
    static doughnutChart(canvas, data, options = {}) {
        return this.create(canvas, {
            type: 'doughnut',
            ...data,
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '70%',
                ...options
            }
        });
    }

    /**
     * Create a scatter plot
     * @param {HTMLCanvasElement} canvas - Canvas element
     * @param {Object} data - Chart data
     * @param {Object} options - Additional options
     * @returns {Chart} Chart instance
     */
    static scatterChart(canvas, data, options = {}) {
        return this.create(canvas, {
            type: 'scatter',
            ...data,
            options: {
                responsive: true,
                maintainAspectRatio: false,
                ...options
            }
        });
    }

    /**
     * Create a comparison chart for benchmark results
     * @param {HTMLCanvasElement} canvas - Canvas element
     * @param {Array} endpoints - Array of endpoint objects with metrics
     * @returns {Chart} Chart instance
     */
    static comparisonChart(canvas, endpoints) {
        const labels = endpoints.map(ep => ep.name);
        const ttftData = endpoints.map(ep => ep.avgTTFT || 0);
        const latencyData = endpoints.map(ep => ep.avgLatency || 0);
        const tpsData = endpoints.map(ep => ep.avgTPS || 0);

        return this.create(canvas, {
            type: 'bar',
            labels: labels,
            datasets: [
                {
                    label: 'TTFT (ms)',
                    data: ttftData,
                    backgroundColor: '#38bdf8',
                    borderRadius: 4
                },
                {
                    label: 'Latency (ms)',
                    data: latencyData,
                    backgroundColor: '#22c55e',
                    borderRadius: 4
                },
                {
                    label: 'TPS',
                    data: tpsData,
                    backgroundColor: '#f59e0b',
                    borderRadius: 4
                }
            ],
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        beginAtZero: true,
                        title: {
                            display: true,
                            text: 'Values'
                        }
                    }
                }
            }
        });
    }
}

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
    module.exports = ChartConfiguration;
}
