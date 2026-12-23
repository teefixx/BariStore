"""Pack and validate a BSM. The files of the folder `assets` beside the manifest that it names go in too. Optional
Ed25519 signing reads a password-protected PEM."""
import argparse
import base64
import getpass
import io
import json
import pathlib
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from baristore import modules

parser = argparse.ArgumentParser()
parser.add_argument("manifest",type=pathlib.Path)
parser.add_argument("output",type=pathlib.Path)
parser.add_argument("--key",type=pathlib.Path)
args=parser.parse_args()
raw=args.manifest.read_bytes()
manifest=modules.validate(json.loads(raw,object_pairs_hook=modules.unique))
sig=None
if args.key:
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key=s.load_pem_private_key(args.key.read_bytes(),password=getpass.getpass("Key password: ").encode())
    if not isinstance(key, Ed25519PrivateKey):
        parser.error("Expected an Ed25519 private key")
    encode=lambda v:base64.b64encode(v).decode()
    sig=dict(key=encode(key.public_key().public_bytes(s.Encoding.Raw,s.PublicFormat.Raw)),signature=encode(key.sign(raw)))
buffer=io.BytesIO()
with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED) as z:
    z.writestr("module.json",raw)
    if sig:
        z.writestr("signature.json",json.dumps(sig))
    for name,sha in manifest.get("assets",{}).items():
        content=(args.manifest.parent/"assets"/name).read_bytes()
        if modules.digest(content)!=sha:
            parser.error("%s: its SHA-256 is %s"%(name,modules.digest(content)))
        z.writestr("assets/"+name,content)
data=buffer.getvalue()
m,fingerprint,_=modules.unpack(data)
with args.output.open("xb") as f:
    f.write(data)
print(m["id"],m["version"],fingerprint or "unsigned")
print("Package SHA-256",modules.digest(data))
