FROM nginx:1.27.5-alpine

COPY 00-ws-map.conf /etc/nginx/conf.d/00-ws-map.conf
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY static/ /usr/share/nginx/html/

EXPOSE 80

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -q --spider http://127.0.0.1/healthz || exit 1
