from urllib.parse import quote

import requests

SEND_TIMEOUT_SECONDS = 300
LOOKUP_TIMEOUT_SECONDS = 10


def is_whatsapp_target(target: str) -> bool:
    # WhatsApp chat ids always carry a server suffix (@c.us, @g.us, @lid).
    # Signal numbers, UUIDs and group ids never contain "@".
    return "@" in target


def _parse_attachment(attachment: str) -> dict:
    # Bots emit "data:image/png;filename=chart.png;base64,<data>".
    mimetype = "image/png"
    filename = "image.png"
    data = attachment
    if attachment.startswith("data:") and "," in attachment:
        header, data = attachment[len("data:") :].split(",", 1)
        for index, part in enumerate(header.split(";")):
            if index == 0 and part:
                mimetype = part
            elif part.startswith("filename="):
                filename = part[len("filename=") :]
    return {"mimetype": mimetype, "filename": filename, "data": data}


def _chat_id(value: object) -> str:
    """One spelling for the ids of all WAHA engines: no device number, @c.us for phone numbers."""
    if isinstance(value, dict):
        value = value.get("_serialized") or value.get("$1") or f"{value.get('user', '')}@{value.get('server', '')}"
    if not isinstance(value, str):
        return ""
    local, _, server = value.partition("@")
    if not local or not server:
        return ""
    return f"{local.partition(':')[0]}@{'c.us' if server == 's.whatsapp.net' else server}"


def _ids(entry: object, *keys: str) -> set[str]:
    if not isinstance(entry, dict):
        return set()
    return {_chat_id(entry.get(key)) for key in keys} - {""}


def _is_member(participants: object, own_ids: set[str]) -> bool | None:
    """None when the participants do not tell, for example because they were not loaded."""
    own_kinds = {own_id.partition("@")[2] for own_id in own_ids}
    comparable = isinstance(participants, list) and bool(participants)
    for participant in participants if comparable else []:
        ids = _ids(participant, "id", "phoneNumber", "lid", "JID", "PhoneNumber", "LID")
        if ids & own_ids:
            return True
        comparable = comparable and any(i.partition("@")[2] in own_kinds for i in ids)
    return False if comparable else None


class WhatsAppClient:
    def __init__(self, api_url: str, api_key: str, session: str = "default") -> None:
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.session = session

    def _post(self, path: str, payload: dict) -> None:
        response = requests.post(
            f"{self.api_url}{path}",
            json={"session": self.session, **payload},
            headers={"X-Api-Key": self.api_key},
            timeout=SEND_TIMEOUT_SECONDS,
        )
        response.raise_for_status()

    def send_message(self, chat_id: str, message: str, attachments: list[str] | None = None) -> None:
        # Groups and direct chats share one endpoint; the chat id says which.
        if message or not attachments:
            self._post("/api/sendText", {"chatId": chat_id, "text": message})
        for attachment in attachments or []:
            self._post("/api/sendImage", {"chatId": chat_id, "file": _parse_attachment(attachment)})

    def _get(self, path: str) -> object:
        response = requests.get(
            f"{self.api_url}{path}", headers={"X-Api-Key": self.api_key}, timeout=SEND_TIMEOUT_SECONDS
        )
        response.raise_for_status()
        return response.json()

    def leave_group(self, group_id: str) -> None:
        self._post(f"/api/{self.session}/groups/{quote(group_id, safe='')}/leave", {})

    def list_groups(self) -> list[dict]:
        """The groups the bot is in now, as {"id", "name"}.

        A group is also listed, with "unknown": True, when WhatsApp does not
        tell whether the bot is in it: WEBJS keeps some group chats without
        their participants. One such group must not block all the others.
        Raises requests.RequestException when the list cannot be read.
        """
        own_ids = _ids(self._get(f"/api/sessions/{self.session}/me"), "id", "lid", "jid")
        if not own_ids:
            raise requests.RequestException("WhatsApp session does not know its own id")
        # Not exclude=participants: the default engine (WEBJS) lists every group
        # chat it has, and only the participants say whether the bot is in it.
        groups = self._get(f"/api/{self.session}/groups")
        if isinstance(groups, dict):  # NOWEB answers {id: group}
            groups = list(groups.values())
        if not isinstance(groups, list):
            raise requests.RequestException("Unexpected WhatsApp group list")
        result = []
        for group in groups:
            group_id = _chat_id(group.get("id") or group.get("JID")) if isinstance(group, dict) else ""
            if not group_id:
                raise requests.RequestException("Unexpected WhatsApp group list")
            metadata = group.get("groupMetadata") or {}
            participants = metadata.get("participants") or group.get("participants") or group.get("Participants")
            member = _is_member(participants, own_ids)
            if member is not False:
                name = group.get("name") or group.get("subject") or group.get("Name") or metadata.get("subject")
                result.append({"id": group_id, "name": name or "", **({} if member else {"unknown": True})})
        return result

    def phone_for_lid(self, lid: str) -> str | None:
        # WAHA answers {"lid": "...@lid", "pn": "491701234567@c.us"}, pn null if unknown.
        try:
            response = requests.get(
                f"{self.api_url}/api/{self.session}/lids/{quote(lid, safe='')}",
                headers={"X-Api-Key": self.api_key},
                timeout=LOOKUP_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            pn = response.json().get("pn") or ""
        except (requests.RequestException, ValueError):
            return None
        local = pn.partition("@")[0]
        return f"+{local}" if local.isdigit() else None
