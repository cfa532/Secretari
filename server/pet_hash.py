import hashlib
import os
import base64
import binascii
import hmac
ROUNDS = 1000

def get_password_hash(password):
    salt = os.urandom(16)  # Smaller salt for demonstration; 32 bytes is more secure
    hashed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, ROUNDS)  # Reduced iterations

    # Storing the salt along with the hash is crucial
    storage = base64.b64encode(salt + hashed).decode('utf-8')
    return storage

def verify_password(plain_password, hashed_password):
    """Retain the existing hash format while rejecting malformed hashes safely."""
    try:
        storage = base64.b64decode(hashed_password.encode("utf-8"), validate=True)
    except (ValueError, binascii.Error, AttributeError):
        return False
    if len(storage) != 48:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), storage[:16], ROUNDS)
    return hmac.compare_digest(candidate, storage[16:])
