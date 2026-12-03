import hashlib


def hash_invitation_token(token: str) -> str:
    if not token:
        raise ValueError("Invitation token must not be empty")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
