"""Aviation Weather Risk: data layer and hazard models."""
import os

import certifi

# python.org builds ship without CA certificates; point every HTTPS client at certifi's bundle.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
