# SC4MP Server

A multiplayer gameserver for the PC videogame [SimCity 4](https://en.wikipedia.org/wiki/SimCity_4). Uses [python 3.8.10](https://www.python.org/downloads/release/python-3810/), [pyinstaller](https://pyinstaller.org/) and [Inno Setup](https://jrsoftware.org/isinfo.php) script. Built to work with the [SC4MP Client](https://github.com/sc4multiplayer/sc4mp-client).


# Installation

Download and run the installer from the [latest release](https://github.com/sc4multiplayer/sc4mp-server/releases/latest).

Alternatively, use the [SC4MP Server Dockerizer](https://github.com/andreRBarata/sc4mp-server-docker) by [andreRBarata](https://github.com/andreRBarata) and deploy your server as a [Docker](https://www.docker.com/) container.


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

`Save`, `Token`, `Subscr`, `Chat` and `Status` (and, on private servers, `PlgTbl`, `PlgDat`, `RgnTbl` and `RgnDat`) need these request headers:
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
  "player_status": <bool>,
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
Subscribes to the server's events (chat messages, players joining and leaving, new cities, and what players are doing, eg. the city they have open) and keeps the connection open to stream them. Requires the user authentication headers. When the server has a password, players without it can still subscribe as guests if the server allows guest chat.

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
The first events are the recent chat history, each marked `"history": true`, followed by a `welcome` event, then a `status_reset` event and a `status` event for each other player who sent their status. The events are:
```json
{"event": "chat", "user_id": "<uuid>", "name": "<mayor name>", "message": "<text>", "time": <seconds since the epoch>, "city": "<city name>", "region": "<region>"}
{"event": "city_founded", "user_id": "<uuid>", "name": "<mayor name>", "city": "<city name>", "region": "<region>", "coords": [<x>, <y>], "reclaimed": <bool>, "time": <seconds since the epoch>}
{"event": "user_join", "user_id": "<uuid>", "name": "<mayor name>"}
{"event": "user_leave", "user_id": "<uuid>", "name": "<mayor name>"}
{"event": "welcome", "server_name": "<string>", "motd": "<string>"}
{"event": "status_reset"}
{"event": "status", "user_id": "<uuid>", "name": "<mayor name>", "region": "<region>", "coords": [<x>, <y>], "visiting": <bool>, "idle": <bool>}
```
`city` and `region` on `chat` events are only sent for players who have saved a city, and `motd` only when the server has a message of the day. `reclaimed` is `true` when a player took over another mayor's city. A `status` event is sent when a player's status changes (see `Status`). `region` is left out when it isn't known or the player doesn't share it, and `coords`, `visiting` and `idle` when the player has no city open (they closed it, stopped sharing it, or left the server). `status_reset` means the `status` events that follow are everyone's status now.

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

### COMMAND_STATUS (`Status`)
Tells the server what the player is doing now, each time with the whole status. Launchers send it when it changes, and while subscribed, every minute or so in place of a `Ping`. The other subscribed players get it as a `status` event (see `Subscr`), and it's dropped when the player's subscription ends. Requires the user authentication headers (not as a guest), and the player must be subscribed. Only sent to servers whose info has `"player_status": true`. It's only shown to players: nothing else on the server depends on it.

The status fields are below. A field that's left out isn't known, or there's none, and unknown fields are ignored, so fields can be added later without breaking older launchers or servers.
- `mayor`: the mayor name the player uses in game. It's only shown for players who haven't saved a city on the server yet, shortened and filtered like names in chat; others are shown with their name in chat, so no one can pass for another mayor.
- `region`: the region the player is in, one of the server's regions.
- `coords`: the city the player has open, as its tile (the coordinates of its top-left corner) in `region`.

The server adds to the event:
- `visiting`: the city belongs to another mayor, whose claim hasn't expired.
- `idle`: the status hasn't changed, and the city hasn't been saved, for `idle_time` seconds (checked whenever the status comes).

A player's changes are passed on at most every `status_interval` seconds; a change held back is passed on with a later status.

**Request:**
```json
{"version": "<client version>", "user_id": "<uuid>", "password": "<password>", "mayor": "<mayor name>", "region": "<region>", "coords": [<x>, <y>]}
```

**Response:**
```json
{"status": "success"}  // or {"error": "<reason>"}, eg. "Invalid city location."
```

---
