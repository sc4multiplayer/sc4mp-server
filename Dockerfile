# Python 3.8, the same as the Windows builds. Python 3.8 is end-of-life, so this base image (Python 3.8.20, Debian 12) no longer gets updates.
FROM python:3.8.20-slim-bookworm

# The server runs as this user, so the files in /data are owned by UID 1000 and GID 1000. Use `--user` to run it as another user.
RUN groupadd --gid 1000 sc4mp \
	&& useradd --uid 1000 --gid 1000 --no-create-home --shell /usr/sbin/nologin sc4mp \
	&& mkdir /data \
	&& chown sc4mp:sc4mp /data

WORKDIR /app

COPY . .

# Print output immediately so it shows up in `docker logs`
ENV PYTHONUNBUFFERED=1

# A user name for the server's generated default name, which it otherwise can't find when it runs with `--user` as a user ID that has no name in the image
ENV USER=sc4mp

# Instead of "<user> on <container ID>"
ENV SC4MP_INFO_SERVER_NAME="SC4MP Server"

# Server directory (config, plugins, regions, databases and backups)
VOLUME /data

EXPOSE 7240

USER sc4mp

# Pings the server on the port from `SC4MP_NETWORK_PORT` or `serverconfig.ini` (pings aren't logged)
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
	CMD python -c "import configparser, os; from core.networking import ClientSocket; c = configparser.RawConfigParser(); c.read('/data/serverconfig.ini'); ClientSocket(('127.0.0.1', int(os.environ.get('SC4MP_NETWORK_PORT', c.get('NETWORK', 'port', fallback=7240)))), 5).ping()"

CMD ["python", "sc4mpserver.py", "--server-path", "/data", "--skip-update"]
