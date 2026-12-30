"""A thin wrapper around HTTP calls to the Cloudex API."""

from typing import Any

import httpx2 as httpx


class ApiError(Exception):
    """The API answered with an error, or could not be reached."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ApiClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(base_url=base_url, timeout=10, transport=transport)
        self.token: str | None = None
        self.role: str | None = None
        self.email: str | None = None

    def login(self, email: str, password: str) -> None:
        data = self._send_request("POST", "/api/auth/login", json={"email": email, "password": password})
        self.token, self.role, self.email = data["token"], data["role"], email

    def logout(self) -> None:
        self.token = self.role = self.email = None

    def get(self, path: str, **params: Any) -> Any:
        return self._send_request("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return self._send_request("POST", path, json=body)

    def patch(self, path: str, body: dict[str, Any]) -> Any:
        return self._send_request("PATCH", path, json=body)

    def _send_request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            response = self._http.request(method, path, headers=headers, **kwargs)
        except (httpx.ConnectError, httpx.TimeoutException) as error:
            raise ApiError(
                "SERVER_UNREACHABLE",
                "Cannot reach the server. Is it running (uvicorn app.main:app)?",
            ) from error

        if response.is_success:
            return response.json()
        try:
            error = response.json()["error"]
            raise ApiError(error["code"], error["message"])
        except (ValueError, KeyError, TypeError):
            raise ApiError(f"HTTP_{response.status_code}", response.text[:200]) from None
