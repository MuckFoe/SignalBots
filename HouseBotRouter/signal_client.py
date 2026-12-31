import base64

import requests

SEND_TIMEOUT_SECONDS = 300


def _api_group_id(group_id: str) -> str:
    if group_id.startswith("group."):
        return group_id
    return "group." + base64.b64encode(group_id.encode("utf-8")).decode("ascii")


class SignalClient:
    def __init__(self, api_url: str, from_number: str) -> None:
        self.api_url = api_url.rstrip("/")
        self.from_number = from_number

    def _post_send(self, recipients: list[str], message: str, attachments: list[str] | None = None) -> None:
        url = f"{self.api_url}/v2/send"
        payload: dict = {
            "message": message,
            "number": self.from_number,
            "recipients": recipients,
        }
        if attachments:
            payload["base64_attachments"] = attachments
        response = requests.post(url, json=payload, timeout=SEND_TIMEOUT_SECONDS)
        response.raise_for_status()

    def send_message(self, to_number: str, message: str, attachments: list[str] | None = None) -> None:
        self._post_send([to_number], message, attachments)

    def send_group_message(self, group_id: str, message: str, attachments: list[str] | None = None) -> None:
        self._post_send([_api_group_id(group_id)], message, attachments)

    def leave_group(self, group_id: str) -> None:
        response = requests.post(
            f"{self.api_url}/v1/groups/{self.from_number}/{_api_group_id(group_id)}/quit",
            timeout=SEND_TIMEOUT_SECONDS,
        )
        response.raise_for_status()

    def list_groups(self) -> list[dict]:
        """The groups the bot is in now, as {"id", "name"}, with the id the webhook uses.

        Raises requests.RequestException when the list, or whether the bot is
        in one of its groups, cannot be read.
        """
        response = requests.get(f"{self.api_url}/v1/groups/{self.from_number}", timeout=SEND_TIMEOUT_SECONDS)
        response.raise_for_status()
        groups = response.json()
        # Groups the bot has left stay in the list. The server's version (0.100) has no "member"
        # flag, only the members' numbers; a left group has none or only the others.
        if not isinstance(groups, list) or not all(
            isinstance(group, dict)
            and group.get("internal_id")
            and (isinstance(group.get("member"), bool) or isinstance(group.get("members"), list))
            for group in groups
        ):
            raise requests.RequestException("Unexpected Signal group list")
        return [
            {"id": group["internal_id"], "name": group.get("name") or ""}
            for group in groups
            if group.get("member", self.from_number in (group.get("members") or []))
        ]
