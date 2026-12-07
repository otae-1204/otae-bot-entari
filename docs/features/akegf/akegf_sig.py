"""AKEGF v1.2 RSA-PSS signing helpers (JCS / RFC 8785 for JSON without floats)."""
import base64, hashlib, json
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

PREFIX = b"AKEGF-RSA-PSS-v1\n"
PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)

def b64u(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def unb64u(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def _no_dupes(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)): raise ValueError("duplicate member name")
    return dict(pairs)

def load(text): return json.loads(text, object_pairs_hook=_no_dupes)

def jcs(v):
    if isinstance(v, dict):
        items = sorted(v.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + jcs(x) for k, x in items) + "}"
    if isinstance(v, list): return "[" + ",".join(jcs(x) for x in v) + "]"
    if isinstance(v, float): raise ValueError("floats not supported")
    return json.dumps(v, ensure_ascii=False)

def message(doc):
    d = dict(doc); info = dict(d["info"]); info.pop("rsa_signature", None); d["info"] = info
    return PREFIX + jcs(d).encode("utf-8")

def kid_of(pub): return b64u(hashlib.sha256(pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).digest())

def sign(doc, priv, provider):
    doc = dict(doc); doc["info"] = {**doc["info"], "version": "v1.2", "export_provider": provider}
    doc["info"].pop("rsa_signature", None)
    sig = priv.sign(message(doc), PSS, hashes.SHA256())
    doc["info"]["rsa_signature"] = kid_of(priv.public_key()) + "." + b64u(sig)
    return doc

def verify(doc, key_entry):
    kid, sig = doc["info"]["rsa_signature"].split(".")
    assert key_entry["kid"] == kid and key_entry["provider"] == doc["info"]["export_provider"] and key_entry["alg"] == "PS256" and key_entry["status"] == "active"
    pub = serialization.load_der_public_key(unb64u(key_entry["public_key"]))
    assert kid_of(pub) == kid
    pub.verify(unb64u(sig), message(doc), PSS, hashes.SHA256())
    return True
