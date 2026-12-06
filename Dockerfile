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

# Pings the server on the port from `SC4MP_NETWORK_PORT` or `serverconfig.ini` (pings aren't logged)
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
	CMD python -c "import configparser, os; from core.networking import ClientSocket; c = configparser.RawConfigParser(); c.read('/data/serverconfig.ini'); ClientSocket(('127.0.0.1', int(os.environ.get('SC4MP_NETWORK_PORT', c.get('NETWORK', 'port', fallback=7240)))), 5).ping()"

# Starts as root only to give the server's user the files in /data that belong to someone else, then runs the server as that user
#  -> files added with `docker cp` belong to root, and so does a host folder that Docker creates for `-v`
#  -> the server couldn't write to them, so it would stop at startup and the container would restart over and over
#  -> `chown -h` changes a link itself rather than the file it points to, so a link in /data can't hand over a file outside it
#  -> `exec setpriv` replaces the shell with the server, so the server still gets the signal from `docker stop`
#  -> started with `--user`, the container isn't root, so nothing is changed and the server runs as that user
ENTRYPOINT ["sh", "-c", "if [ \"$(id -u)\" = 0 ]; then find /data ! -user sc4mp -exec chown -h sc4mp:sc4mp {} +; exec setpriv --reuid=sc4mp --regid=sc4mp --init-groups \"$@\"; fi; exec \"$@\"", "sh"]

CMD ["python", "sc4mpserver.py", "--server-path", "/data", "--skip-update"]
