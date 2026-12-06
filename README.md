# SC4MP Server

A multiplayer gameserver for the PC videogame [SimCity 4](https://en.wikipedia.org/wiki/SimCity_4). Uses [python 3.8.10](https://www.python.org/downloads/release/python-3810/), [pyinstaller](https://pyinstaller.org/) and [Inno Setup](https://jrsoftware.org/isinfo.php) script. Built to work with the [SC4MP Client](https://github.com/sc4multiplayer/sc4mp-client).


# Installation

Download and run the installer from the [latest release](https://github.com/sc4multiplayer/sc4mp-server/releases/latest).

Alternatively, run the server as a [Docker](https://www.docker.com/) container (see [Running with Docker](#running-with-docker)).


# Running with Docker

An image is published to `ghcr.io/sc4multiplayer/sc4mp-server` for each release, for `linux/amd64` and `linux/arm64`:

```sh
docker run -d --name sc4mp --restart unless-stopped -p 7240:7240 -v sc4mp:/data -e SC4MP_INFO_SERVER_NAME="My Server" ghcr.io/sc4multiplayer/sc4mp-server
```

The image is tagged with each release's version (its git tag without the `v`), with its major and minor version, and with `latest`. A pre-release only gets its version tag. The `edge` tag is built from the `feature` branch, for testing.

- **Data:** the server directory (`serverconfig.ini`, plugins, regions, databases, backups and the log) is the `/data` volume. Add plugins and regions there while the server is stopped, as with any server (e.g. `docker stop sc4mp`, `docker cp MyRegion sc4mp:/data/Regions/` and `docker start sc4mp`).
- **Port:** port `7240` must be reachable from the internet for players to connect. If you change the port, publish the same port number outside and inside the container (e.g. `-p 7241:7241 -e SC4MP_NETWORK_PORT=7241`), because the server tells the server list its own port.
- **Name and server list:** the container's server is named "SC4MP Server" unless you set `SC4MP_INFO_SERVER_NAME`. The image sets that variable, so change the name with it rather than in `serverconfig.ini`. Like any server, it is listed in the launcher's server browser (`discoverable`) unless you set `SC4MP_NETWORK_DISCOVERABLE=false`.
- **Server ID:** the server creates its `server_id` the first time it starts and saves it in `/data/serverconfig.ini`, so it stays the same when the container is recreated. Keep the volume: a new `server_id` means players lose their claims. To move a server from another install (or from the old community image), copy its `serverconfig.ini` and folders into the volume, or set `SC4MP_INFO_SERVER_ID` to its old ID.
- **User:** the server runs as user ID 1000 and group ID 1000. When the container starts, it gives them any files in `/data` that belong to another user, such as files added with `docker cp` or a folder on the host that Docker created, so the server can write to them. To keep a folder on the host (e.g. `-v ./data:/data`) owned by your own user instead, run the container as that user with `--user "$(id -u):$(id -g)"` (`user:` in compose); the container then changes nothing, so the folder must be writable by that user.
- **Time zone:** the container uses UTC unless you set `TZ` (e.g. `-e TZ=America/New_York`). Claim and chat times use the server's time zone.
- **Health:** the container's health check pings the server every 30 seconds (pings aren't logged); `docker ps` shows `healthy` once it's listening.
- **Shared address:** where all players reach the container from one address (eg. Docker Desktop, or rootless Docker), the `max_ip_users` and `request_limit` limits count them together.

To stop the server, use `docker stop sc4mp`. The server finishes the requests it's handling and exits, usually within a second. Docker kills it if it takes longer than 10 seconds; to give it longer, use `docker stop -t 60 sc4mp` (`stop_grace_period: 1m` in compose). `docker logs sc4mp` should end with `Shutting down...`.

To update, pull the new image and recreate the container on the same volume. The server's own updater and system tray icon are not used in the container.

```sh
docker pull ghcr.io/sc4multiplayer/sc4mp-server
docker stop sc4mp
docker rm sc4mp
docker run -d --name sc4mp --restart unless-stopped -p 7240:7240 -v sc4mp:/data -e SC4MP_INFO_SERVER_NAME="My Server" ghcr.io/sc4multiplayer/sc4mp-server
```

With [Docker Compose](https://docs.docker.com/compose/), for example a private server with a password (`docker compose pull && docker compose up -d` to update):

```yaml
services:
  sc4mp-server:
    image: ghcr.io/sc4multiplayer/sc4mp-server
    ports:
      - "7240:7240"
    volumes:
      - sc4mp:/data
    environment:
      SC4MP_INFO_SERVER_NAME: "My Private Server"
      SC4MP_NETWORK_DISCOVERABLE: "false"
      SC4MP_SECURITY_PASSWORD_ENABLED: "true"
      SC4MP_SECURITY_PASSWORD: "change-me"
      TZ: "America/New_York"
    stop_grace_period: 1m
    restart: unless-stopped

volumes:
  sc4mp:
```

To build the image yourself instead, use the included `Dockerfile` and `docker-compose.yml` (which keeps the data in `./data`): `mkdir data && docker compose up -d --build`.

## Settings from environment variables

Any option in `serverconfig.ini` can be set with an environment variable named `SC4MP_<SECTION>_<OPTION>`, in Docker or not. Environment variables take priority over `serverconfig.ini` and are not written to it, so a password given this way stays out of the file. On/off options accept `true`/`false`, `yes`/`no`, `on`/`off` and `1`/`0` (in any case), and `none` sets an option to "None". An invalid value is logged and the value from `serverconfig.ini` is used instead. The options are described in `Readme.html`.

| Variable | Config option |
|----------|---------------|
| `SC4MP_NETWORK_HOST` | `[NETWORK] host` |
| `SC4MP_NETWORK_PORT` | `[NETWORK] port` |
| `SC4MP_NETWORK_DISCOVERABLE` | `[NETWORK] discoverable` |
| `SC4MP_NETWORK_DOMAIN` | `[NETWORK] domain` |
| `SC4MP_INFO_SERVER_ID` | `[INFO] server_id` |
| `SC4MP_INFO_SERVER_NAME` | `[INFO] server_name` (the image sets it to "SC4MP Server") |
| `SC4MP_INFO_SERVER_DESCRIPTION` | `[INFO] server_description` |
| `SC4MP_INFO_SERVER_URL` | `[INFO] server_url` |
| `SC4MP_SECURITY_PRIVATE` | `[SECURITY] private` |
| `SC4MP_SECURITY_PASSWORD_ENABLED` | `[SECURITY] password_enabled` |
| `SC4MP_SECURITY_PASSWORD` | `[SECURITY] password` |
| `SC4MP_SECURITY_MAX_IP_USERS` | `[SECURITY] max_ip_users` |
| `SC4MP_RULES_CLAIM_DURATION` | `[RULES] claim_duration` |
| `SC4MP_RULES_MAX_REGION_CLAIMS` | `[RULES] max_region_claims` |
| `SC4MP_RULES_GODMODE_FILTER` | `[RULES] godmode_filter` |
| `SC4MP_RULES_USER_PLUGINS` | `[RULES] user_plugins` |
| `SC4MP_PERFORMANCE_REQUEST_LIMIT` | `[PERFORMANCE] request_limit` |
| `SC4MP_PERFORMANCE_MAX_REQUEST_THREADS` | `[PERFORMANCE] max_request_threads` |
| `SC4MP_PERFORMANCE_CONNECTION_TIMEOUT` | `[PERFORMANCE] connection_timeout` |
| `SC4MP_PERFORMANCE_FILETABLE_UPDATE_INTERVAL` | `[PERFORMANCE] filetable_update_interval` |
| `SC4MP_CHAT_CHAT_ENABLED` | `[CHAT] chat_enabled` |
| `SC4MP_CHAT_CHAT_HISTORY` | `[CHAT] chat_history` |
| `SC4MP_CHAT_CHAT_FILTER` | `[CHAT] chat_filter` |
| `SC4MP_CHAT_CHAT_MOTD` | `[CHAT] chat_motd` |
| `SC4MP_CHAT_CHAT_MOTD_INTERVAL` | `[CHAT] chat_motd_interval` |
| `SC4MP_CHAT_GUEST_CHAT` | `[CHAT] guest_chat` |
| `SC4MP_BACKUPS_SERVER_BACKUP_INTERVAL` | `[BACKUPS] server_backup_interval` |
| `SC4MP_BACKUPS_BACKUP_SERVER_ON_STARTUP` | `[BACKUPS] backup_server_on_startup` |
| `SC4MP_BACKUPS_MAX_SERVER_BACKUP_DAYS` | `[BACKUPS] max_server_backup_days` |
| `SC4MP_BACKUPS_MAX_SAVEGAME_BACKUPS` | `[BACKUPS] max_savegame_backups` |
| `SC4MP_UPDATES_AUTO_UPDATE` | `[UPDATES] auto_update` (only the Windows executable updates itself) |
| `SC4MP_UI_ENABLED` | `[UI] enabled` (Windows executable only) |


# Usage

Follow the instructions included in the `Readme.html` file.


# Compiling

To compile the source code, run the `setup.py` script.


# Protocol

This section is meant for developers using the SC4MP protocol. Here you can find examples of requests and responses from the server, useful for creating a server scanner or client appplication for the SC4MP network.

The SC4MP protocol is a lightweight, binary-framed JSON-based protocol designed for reliable TCP communication between SC4MP clients and servers. All messages begin with a **16-byte fixed header** followed by a variable-length JSON payload.

Communication uses **request-response** semantics — every client request expects a corresponding server response with the same command code.


---

## Message Structure

| Section | Size | Description |
|----------|------|-------------|
| Protocol Identifier | 5 bytes | Always `"SC4MP"` |
| Message Type | 3 bytes | `"Req"` for requests, `"Res"` for responses |
| Command Code | 6 bytes | ASCII command name, null-padded |
| Header Length | 2 bytes | Unsigned short (`H`, little-endian), specifies length of JSON payload (0 for no headers) |
| Headers | Variable | UTF-8 JSON-encoded key-value pairs |

Every response also carries the server's info headers (the same ones as the `Info` response). When a request fails, the response has an `error` header with the reason instead, eg. `{"error": "Incorrect password."}`.

Some commands send more data after the response, either as a **length-prefixed JSON** value (a 4-byte unsigned int, little-endian, giving the length of the UTF-8 JSON that follows) or as raw bytes. File tables are lists of `["<md5>", <filesize>, "<relative_path>"]` entries.

### Authentication

`Save`, `Token`, `Subscr` and `Chat` (and, on private servers, `PlgTbl`, `PlgDat`, `RgnTbl` and `RgnDat`) need these request headers:
```json
{"version": "<client version>", "user_id": "<uuid>", "password": "<password>"}
```
`password` is only checked when the server has one. Clients older than the server's major and minor version are refused.


---

## Commands

### COMMAND_ADD_SERVER (`AddSrv`)
Adds the requesting server to another server’s list. If `host` is empty, the address the request came from is used. Fails if the server isn't discoverable.

**Request:**
```json
{"host": "<hostname>", "port": <port>}
```

**Response:**
```json
{"status": "success"}
```

---

### COMMAND_CHECK_PASSWORD (`ChkPwd`)
Verifies a server password.

**Request:**
```json
{"password": "<password>"}
```

**Response:**
```json
{"status": "success"}  // or {"status": "failure"}
```

---

### COMMAND_INFO (`Info`)
Retrieves general server information.

**Request:**
```json
{}
```

**Response:**
```json
{
  "server_id": "<string>",
  "server_name": "<string>",
  "server_description": "<string>",
  "server_url": "<string>",
  "server_version": "<string>",
  "private": <bool>,
  "password_enabled": <bool>,
  "user_plugins_enabled": <bool>,
  "claim_duration": <int or null>,
  "max_region_claims": <int or null>,
  "godmode_filter": <bool>,
  "chat_enabled": <bool>,
  "guest_chat": <bool>,
  "time": "YYYY-MM-DD HH:MM:SS"
}
```

---

### COMMAND_PASSWORD_ENABLED (`PwdEnb`)
Checks if the server requires a password.

**Response:**
```json
{"password_enabled": true}
```

---

### COMMAND_PING (`Ping`)
Verifies connectivity.

**Response:**
```json
{}
```

---

### COMMAND_PLUGINS_TABLE (`PlgTbl`)
Retrieves a list of available plugin files.

**Response:**
```json
{}
```
Followed by the file table as length-prefixed JSON:
```json
[
  ["<md5>", <filesize>, "<relative_path>"],
  ...
]
```

---

### COMMAND_PLUGINS_DATA (`PlgDat`)
Requests actual plugin data after receiving a plugin table.

**Sequence:**
1. Request, and the server responds with `{}`.
2. The client sends the entries it wants, from the file table, as length-prefixed JSON.
3. The server sends the files' raw data, one after another, in the same order. It closes the connection instead if an entry isn't in its file table.

---

### COMMAND_PRIVATE (`Prv`)
Indicates whether plugin and region access requires authentication.

**Response:**
```json
{"private": true}
```

---

### COMMAND_REGIONS_TABLE (`RgnTbl`)
Retrieves a list of available region files.

**Response:**
```json
{}
```
Followed by the file table as length-prefixed JSON:
```json
[
  ["<md5>", <filesize>, "<relative_path>"],
  ...
]
```

---

### COMMAND_REGIONS_DATA (`RgnDat`)
Requests actual region data after receiving a region table.

**Sequence:**
1. Request, and the server responds with `{}`.
2. The client sends the entries it wants, from the file table, as length-prefixed JSON.
3. The server sends the files' raw data, one after another, in the same order. It closes the connection instead if an entry isn't in its file table.

---

### COMMAND_SAVE (`Save`)
Pushes a region save to the server.

**Sequence:**
1. Request with the authentication headers, and the server responds with `{}`.
2. The client sends the region name and the size of each savegame as length-prefixed JSON: `["<region>", [<filesize>, ...]]`.
3. The client sends the savegames' raw data, one after another.
4. The server responds again with the result, which is `"ok"` if the save was accepted, or else the reason it wasn't (eg. `"City already claimed."`):
```json
{"result": "ok"}
```

---

### COMMAND_SERVER_LIST (`SrvLst`)
Retrieves the global SC4MP server list. Fails if the server isn't discoverable.

**Response:**
```json
{}
```
Followed by the server list as length-prefixed JSON:
```json
[
  ["<host1>", <port1>],
  ["<host2>", <port2>],
  ...
]
```

---

### COMMAND_USER_ID (`UserId`)
Validates user identity by checking a hashed token.

**Request:**
```json
{"hash": "<sha256(user_id + token)>"} 
```

**Response:**
```json
{"status": "success", "user_id": "<uuid>"}  // or {"status": "failure"}
```

---

### COMMAND_TOKEN (`Token`)
Requests a random token for authentication.

**Request:**
```json
{"user_id": "<uuid>"}
```

**Response:**
```json
{"token": "<random_string>"}
```

---

### COMMAND_TIME (`Time`)
Retrieves the current server time.

**Response:**
```json
{"time": "YYYY-MM-DD HH:MM:SS"}
```

---

### COMMAND_LOADING_BACKGROUND (`LdgBkg`)
Retrieves the loading background image data.

**Response:**
```json
{"size": <integer>}
```
Followed by a binary payload of `<size>` bytes.

---

### COMMAND_SUBSCRIBE (`Subscr`)
Subscribes to the server's events (chat messages, players joining and leaving, and new cities) and keeps the connection open to stream them. Requires the user authentication headers. When the server has a password, players without it can still subscribe as guests if the server allows guest chat.

**Request:**
```json
{"version": "<client version>", "user_id": "<uuid>", "password": "<password>"}
```

**Response:**
```json
{"status": "success"}
```
Followed by a stream of responses on the same connection, each with a list of events (an empty list every few seconds while nothing happens):
```json
{"events": [{"event": "<event type>", ...}, ...]}
```
The first events are the recent chat history, each marked `"history": true`, followed by a `welcome` event. The events are:
```json
{"event": "chat", "user_id": "<uuid>", "name": "<mayor name>", "message": "<text>", "time": <seconds since the epoch>, "city": "<city name>", "region": "<region>"}
{"event": "city_founded", "user_id": "<uuid>", "name": "<mayor name>", "city": "<city name>", "region": "<region>", "coords": [<x>, <y>], "reclaimed": <bool>, "time": <seconds since the epoch>}
{"event": "user_join", "user_id": "<uuid>", "name": "<mayor name>"}
{"event": "user_leave", "user_id": "<uuid>", "name": "<mayor name>"}
{"event": "welcome", "server_name": "<string>", "motd": "<string>"}
```
`city` and `region` on `chat` events are only sent for players who have saved a city, and `motd` only when the server has a message of the day. `reclaimed` is `true` when a player took over another mayor's city.

---

### COMMAND_CHAT (`Chat`)
Sends a chat message to every subscribed player. Requires the user authentication headers (guests may chat if the server allows it). Messages can be up to 500 characters long, and a player can send up to 5 messages every 5 seconds.

**Request:**
```json
{"version": "<client version>", "user_id": "<uuid>", "password": "<password>", "message": "<text>"}
```

**Response:**
```json
{"status": "success"}  // or {"error": "<reason>"}, eg. "You're sending messages too quickly. Wait a few seconds."
```

---
