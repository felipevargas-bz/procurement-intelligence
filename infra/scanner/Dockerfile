FROM clamav/clamav:1.4@sha256:918b668d446b43590ab99ed418b987b38dd8785a938a8d6e15f6836961458a83
COPY . /opt/scanner
USER 100:101
ENTRYPOINT ["sh", "/opt/scanner/start.sh"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=5m CMD printf 'zPING\0' | nc -w 3 127.0.0.1 3310 | grep -aq PONG
