"""Connect HTTP+JSON client for product.v1.ConversationService."""

from __future__ import annotations

import json
from typing import Any

import httpx


class ConversationServiceError(RuntimeError):
    """Raised when a ConversationService Connect RPC fails."""

    def __init__(self, method: str, status_code: int, message: str) -> None:
        super().__init__(f"ConversationService/{method} failed (HTTP {status_code}): {message}")
        self.method = method
        self.status_code = status_code
        self.detail = message


class ConversationClient:
    """Thin Connect HTTP+JSON client for Antigravity's local ConversationService."""

    def __init__(
        self,
        *,
        ls_address: str,
        csrf_token: str = "",
        timeout: float = 30.0,
    ) -> None:
        addr = ls_address.strip()
        if not addr:
            raise ValueError("ANTIGRAVITY_LS_ADDRESS (--ls-address) is required.")
        if addr.startswith(("http://", "https://")):
            self.base_url = addr.rstrip("/")
        else:
            self.base_url = f"http://{addr.rstrip('/')}"
        self.csrf_token = csrf_token
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Connect-Protocol-Version": "1",
        }
        if self.csrf_token:
            headers["x-antigravity-csrf-token"] = self.csrf_token
        return headers

    def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/product.v1.ConversationService/{method}"
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, headers=self._headers(), content=body_bytes)
        except httpx.HTTPError as exc:
            raise ConversationServiceError(method, 0, str(exc)) from exc

        if resp.status_code != 200:
            raise ConversationServiceError(method, resp.status_code, resp.text[:500])

        try:
            data = resp.json()
        except ValueError as exc:
            raise ConversationServiceError(method, resp.status_code, f"Invalid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ConversationServiceError(method, resp.status_code, "Unexpected non-object JSON")
        return data

    def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        resp = self._post("GetConversation", {"conversationId": conversation_id})
        # Spec says top-level Conversation; defensively unwrap if wrapped under "conversation"
        if "conversation" in resp and isinstance(resp["conversation"], dict):
            return resp["conversation"]
        return resp

    def create_conversation(
        self,
        *,
        prompt_text: str,
        project_id: str | None = None,
        title: str | None = None,
        model: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"prompt": [{"text": prompt_text}]}
        if project_id:
            payload["projectId"] = project_id
        if title:
            payload["title"] = title
        if model:
            payload["model"] = model
        if tags:
            payload["tags"] = tags
        resp = self._post("CreateConversation", payload)
        conv = resp.get("conversation")
        if not isinstance(conv, dict) or not str(conv.get("id") or "").strip():
            raise ConversationServiceError(
                "CreateConversation",
                200,
                "Response missing valid conversation.id",
            )
        return conv

    def update_conversation(
        self,
        conversation_id: str,
        *,
        annotations: dict[str, Any],
    ) -> dict[str, Any]:
        return self._post(
            "UpdateConversation",
            {"conversationId": conversation_id, "annotations": annotations},
        )

    def delete_conversation(self, conversation_id: str) -> dict[str, Any]:
        return self._post("DeleteConversation", {"conversationId": conversation_id})

    def list_conversations(
        self,
        *,
        page_size: int = 20,
        include_archived: bool = False,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "pageSize": page_size,
            "includeArchived": include_archived,
        }
        if project_id:
            payload["projectId"] = project_id
        return self._post("ListConversations", payload)
