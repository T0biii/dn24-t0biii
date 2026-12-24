FROM grafana/grafana:13.4.1-slim
# Das kleine Image bringt die Prometheus-Datenquelle nicht mit
RUN grafana cli --pluginsDir /usr/share/grafana/data/plugins-bundled plugins install prometheus 13.3.2
