"""Talking to a client's own FTP/SFTP server.

Named ``gcp/`` by neighbourhood rather than by vendor: it sits behind the same protocol seam
as everything else that reaches outside the process, so the domain logic and its tests run
with no network and no third-party client installed.

``paramiko`` is an optional extra. FTPS uses the standard library, so a client who can offer
FTPS costs no extra dependency at all.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from ..collect import RemoteFile, TransferSource
from ..errors import BqlError, GoogleCloudUnavailable, PreflightError


class SftpTransferGateway:
    """Collects over SFTP, with the host key verified against a pinned fingerprint."""

    def __init__(self, source: TransferSource, credential: str) -> None:
        try:
            import paramiko
        except ImportError as exc:  # pragma: no cover - exercised only without the ftp extra
            raise GoogleCloudUnavailable(
                f"paramiko is not installed, so SFTP collection is unavailable. "
                f'Install it with:  pip install -e ".[ftp]"  ({exc})'
            ) from exc

        source.check_usable()
        self._paramiko = paramiko
        self._source = source
        self._credential = credential
        self._client: Any | None = None

    def __enter__(self) -> SftpTransferGateway:
        transport = self._paramiko.Transport((self._source.host, self._source.resolved_port))
        transport.start_client(timeout=30)
        self._verify_host_key(transport.get_remote_server_key())
        transport.auth_password(self._source.username, self._credential)
        self._client = self._paramiko.SFTPClient.from_transport(transport)
        self._transport = transport
        return self

    def __exit__(self, *_: object) -> None:
        if self._client is not None:
            self._client.close()
        self._transport.close()

    def _verify_host_key(self, key: Any) -> None:
        """Compare the server's key against the pinned fingerprint, before authenticating.

        Order matters: the check happens *before* ``auth_password``, so a server that fails
        verification never receives the credential. Doing it afterwards would verify an
        identity we had already trusted with the secret.
        """
        digest = hashlib.sha256(key.asbytes()).digest()
        actual = "SHA256:" + base64.b64encode(digest).decode().rstrip("=")
        expected = self._source.host_key_fingerprint.strip()
        if not expected.startswith("SHA256:"):
            expected = f"SHA256:{expected}"

        if actual.rstrip("=") != expected.rstrip("="):
            raise PreflightError(
                f"Host key mismatch for {self._source.host}.\n"
                f"  expected  {expected}\n"
                f"  presented {actual}\n"
                "  No credential was sent. Either the server was rebuilt and the client should "
                "confirm the new fingerprint out of band, or something is answering on that "
                "hostname that should not be."
            )

    def list_files(self) -> list[RemoteFile]:
        from datetime import UTC, datetime

        assert self._client is not None
        entries = self._client.listdir_attr(self._source.directory)
        files: list[RemoteFile] = []
        for entry in entries:
            if entry.st_mode is not None and not _is_regular_file(entry.st_mode):
                continue
            files.append(
                RemoteFile(
                    path=f"{self._source.directory.rstrip('/')}/{entry.filename}",
                    size_bytes=int(entry.st_size or 0),
                    modified_at=datetime.fromtimestamp(entry.st_mtime or 0, tz=UTC),
                )
            )
        return files

    def read(self, path: str) -> bytes:
        assert self._client is not None
        with self._client.open(path, "rb") as handle:
            return bytes(handle.read())


class FtpTransferGateway:
    """Collects over FTPS, or plain FTP when a source has explicitly opted in.

    Uses the standard library, so FTPS needs no extra dependency — worth knowing when a
    client's server offers both and someone is choosing between them.
    """

    def __init__(self, source: TransferSource, credential: str) -> None:
        source.check_usable()
        self._source = source
        self._credential = credential
        self._client: Any | None = None

    def __enter__(self) -> FtpTransferGateway:
        from ftplib import FTP, FTP_TLS

        if self._source.protocol == "ftps":
            client = FTP_TLS(timeout=30)
            client.connect(self._source.host, self._source.resolved_port)
            client.login(self._source.username, self._credential)
            # Without this the control channel is encrypted and the *data* channel — the file
            # itself — is not, which is the failure mode that makes "we use FTPS" misleading.
            client.prot_p()
        else:
            client = FTP(timeout=30)
            client.connect(self._source.host, self._source.resolved_port)
            client.login(self._source.username, self._credential)

        client.cwd(self._source.directory)
        self._client = client
        return self

    def __exit__(self, *_: object) -> None:
        if self._client is not None:
            try:
                self._client.quit()
            except Exception:
                self._client.close()

    def list_files(self) -> list[RemoteFile]:
        from datetime import UTC, datetime

        assert self._client is not None
        files: list[RemoteFile] = []
        for name, facts in self._client.mlsd():
            if facts.get("type") != "file":
                continue
            modified = facts.get("modify", "")
            files.append(
                RemoteFile(
                    path=f"{self._source.directory.rstrip('/')}/{name}",
                    size_bytes=int(facts.get("size", 0) or 0),
                    modified_at=(
                        datetime.strptime(modified, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
                        if modified
                        else datetime.now(UTC)
                    ),
                )
            )
        return files

    def read(self, path: str) -> bytes:
        assert self._client is not None
        chunks: list[bytes] = []
        self._client.retrbinary(f"RETR {path}", chunks.append)
        return b"".join(chunks)


def open_transfer(source: TransferSource, credential: str) -> Any:
    """The right gateway for a source's protocol."""
    if source.protocol == "sftp":
        return SftpTransferGateway(source, credential)
    if source.protocol in ("ftps", "ftp"):
        return FtpTransferGateway(source, credential)
    raise BqlError(f"Unsupported protocol {source.protocol!r}.")  # pragma: no cover


def _is_regular_file(st_mode: int) -> bool:
    """True for a regular file. Directories and symlinks are not collected."""
    return (st_mode & 0o170000) == 0o100000
