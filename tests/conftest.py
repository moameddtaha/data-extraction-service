import os
import sys

# Make the project root importable and keep tests away from Loki / real HubSpot.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("LOKI_ENABLED", "false")
os.environ.setdefault("FLASK_ENV", "testing")
