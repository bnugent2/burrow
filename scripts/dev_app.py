"""Offline Burrow entry point for the Textual development console."""

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker

app = BurrowApp(DemoBroker(), None, theme="ember")
