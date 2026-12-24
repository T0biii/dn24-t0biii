# Wie https://peerfinder.dn42.dev/agent/Dockerfile, aber mit fester Prüfsumme:
# Ändert sich der Agent, bricht der Bau ab. Dann erst lesen, danach Summe anpassen.
FROM python:3.14-alpine
RUN apk add --no-cache iputils-ping
ADD --checksum=sha256:d94780dded4da7fb806db346d285529276b28db00057aca8f0c520cd833e4c18 \
    --chmod=0644 \
    https://peerfinder.dn42.dev/agent/peerfinder-agent.py /usr/local/bin/peerfinder-agent.py
USER 10103:10103
ENTRYPOINT ["python", "-I", "-u", "/usr/local/bin/peerfinder-agent.py"]
