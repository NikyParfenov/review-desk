"""Tokens live only in the OS keychain and only this process reads them. Agents never see them.

Reads are cached in memory: the UI polls the overview every few seconds and must not hit the keychain each time
(a flaky or locked read used to show a false "no token"). The cache is updated on every set/delete, so a new
token is used right away, without a restart.
"""
import logging
import threading

import keyring

from . import config

SERVICE = "review-desk"
log = logging.getLogger(__name__)
_cache: dict[int, str] = {}
_lock = threading.Lock()


def _account(repo_id: int) -> str:
    """Repo ids are per data folder: another REVIEW_DESK_HOME (a demo, a test) must never see this one's tokens."""
    home = config.HOME.resolve()
    if home == config.DEFAULT_HOME.resolve():
        return f"repo:{repo_id}"  # the normal install keeps the original account name
    return f"{home}:repo:{repo_id}"


def set_token(repo_id: int, token: str):
    keyring.set_password(SERVICE, _account(repo_id), token)
    with _lock:
        _cache[repo_id] = token


def get_token(repo_id: int) -> str | None:
    with _lock:
        if repo_id in _cache:
            return _cache[repo_id]
    token = keyring.get_password(SERVICE, _account(repo_id))
    if token:
        with _lock:
            _cache[repo_id] = token
    return token


def has_token(repo_id: int) -> bool:
    """For display only: a failed keychain read is logged, not reported as 'no token'."""
    try:
        return bool(get_token(repo_id))
    except keyring.errors.KeyringError as e:
        log.warning("keychain read for repo %s failed: %s", repo_id, e)
        return True


def delete_token(repo_id: int):
    with _lock:
        _cache.pop(repo_id, None)
    try:
        keyring.delete_password(SERVICE, _account(repo_id))
    except keyring.errors.PasswordDeleteError:
        pass
